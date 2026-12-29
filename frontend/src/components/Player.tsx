// The preview player, with the three tiers:
//   "video"  the low-res stream through MAGPIE's own proxy (<video>, or hls.js for HLS)
//   "embed"  YouTube's official IFrame player (its JS API reports the current time)
//   "thumb"  the thumbnail only: the playhead moves with the timeline, keys and typed times
//
// The Clip Trimmer uses the "video" tier with preview.kind "local": a file on
// this computer served by opaque id (/local/<id>) or its 540p proxy (/local-preview/<id>).
//
// The parent talks to whichever is active through one PlayerHandle.
//
// Volume and mute only change what you hear in this window. The downloaded
// file is made by ffmpeg on the server from the original audio, untouched.

import Hls from "hls.js";
import { useEffect, useImperativeHandle, useRef, useState, type Ref } from "react";
import type { PreviewInfo } from "../types";

export type PlayerMode = "video" | "embed" | "thumb";

export interface PlayerHandle {
  time(): number;
  seek(t: number): void;
  play(): void;
  pause(): void;
  paused(): boolean;
  setRate(rate: number): void; // > 0 (reverse shuttle is done by the parent with seeks)
}

interface Props {
  ref: Ref<PlayerHandle>;
  preview: PreviewInfo;
  mode: PlayerMode;
  startAt: number;
  volume: number; // 0..1
  muted: boolean;
  onTime: (t: number) => void;
  onDuration: (d: number) => void;
  onPlaying: (playing: boolean) => void;
  onFail: (reason: string) => void; // the current tier failed: the parent picks the next one
  thumbNote?: string;                // the "thumb" tier's message (default: about links)
}

export function Player({ ref, preview, mode, startAt, volume, muted, onTime, onDuration, onPlaying, onFail, thumbNote }: Props) {
  if (mode === "video" && preview.src) {
    return <VideoPlayer {...{ ref, preview, startAt, volume, muted, onTime, onDuration, onPlaying, onFail }} />;
  }
  if (mode === "embed" && preview.embed) {
    return <YouTubePlayer {...{ ref, videoId: preview.embed.video_id, startAt, volume, muted, onTime, onDuration, onPlaying, onFail }} />;
  }
  return <ThumbPlayer {...{ ref, thumbnail: preview.thumbnail, startAt, onTime, note: thumbNote }} />;
}

// ---------------------------------------------------------------------------
// Tier 1: <video> on the proxied stream

function VideoPlayer({ ref, preview, startAt, volume, muted, onTime, onDuration, onPlaying, onFail }: Omit<Props, "mode" | "thumbNote">) {
  const video = useRef<HTMLVideoElement>(null);
  const [loading, setLoading] = useState(true);

  // Preview loudness (the <video> element's own volume; nothing else changes).
  useEffect(() => {
    const v = video.current;
    if (!v) return;
    v.volume = Math.min(1, Math.max(0, volume));
    v.muted = muted;
  }, [volume, muted]);

  useImperativeHandle(ref, () => ({
    time: () => video.current?.currentTime ?? 0,
    seek: (t) => {
      if (video.current) video.current.currentTime = Math.max(0, t);
    },
    play: () => void video.current?.play().catch(() => undefined),
    pause: () => video.current?.pause(),
    paused: () => video.current?.paused ?? true,
    setRate: (r) => {
      if (video.current) video.current.playbackRate = r;
    },
  }));

  useEffect(() => {
    const v = video.current;
    if (!v || !preview.src) return;
    let hls: Hls | null = null;
    let started = false;
    const fail = (why: string) => onFail(why);
    const onMeta = () => {
      setLoading(false);
      if (isFinite(v.duration) && v.duration > 0) onDuration(v.duration);
      if (!started) {
        started = true;
        if (startAt > 0) v.currentTime = startAt;
      }
    };
    const onErr = () => fail(`The preview stream failed (${v.error?.message || "media error " + (v.error?.code ?? "?")}).`);
    v.addEventListener("loadedmetadata", onMeta);
    v.addEventListener("durationchange", onMeta);
    v.addEventListener("error", onErr);
    if (preview.kind === "hls" && Hls.isSupported()) {
      // Start low (it's only a preview) and never above the player's size.
      hls = new Hls({ startLevel: 0, capLevelToPlayerSize: true, maxBufferLength: 20, enableWorker: true });
      hls.on(Hls.Events.ERROR, (_e, data) => {
        if (data.fatal) fail(`The preview stream failed (${data.details}).`);
      });
      hls.loadSource(preview.src);
      hls.attachMedia(v);
    } else {
      v.src = preview.src;
    }
    return () => {
      v.removeEventListener("loadedmetadata", onMeta);
      v.removeEventListener("durationchange", onMeta);
      v.removeEventListener("error", onErr);
      hls?.destroy();
      v.removeAttribute("src");
      v.load();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [preview.src, preview.kind]);

  // A smooth playhead: read currentTime every animation frame while playing.
  useEffect(() => {
    const v = video.current;
    if (!v) return;
    let raf = 0;
    let last = -1;
    const tick = () => {
      if (v.currentTime !== last) {
        last = v.currentTime;
        onTime(last);
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    const play = () => onPlaying(true);
    const pause = () => onPlaying(false);
    v.addEventListener("play", play);
    v.addEventListener("pause", pause);
    return () => {
      cancelAnimationFrame(raf);
      v.removeEventListener("play", play);
      v.removeEventListener("pause", pause);
    };
  }, [onTime, onPlaying]);

  return (
    <div className="player-box">
      <video ref={video} className="player-video" preload="auto" playsInline poster={preview.thumbnail ?? undefined} />
      {loading && <div className="player-overlay"><span>Loading preview…</span></div>}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Tier 2: YouTube IFrame Player API

interface YTPlayer {
  getCurrentTime(): number;
  getDuration(): number;
  seekTo(t: number, allowSeekAhead: boolean): void;
  playVideo(): void;
  pauseVideo(): void;
  getPlayerState(): number;
  setPlaybackRate(r: number): void;
  setVolume(v: number): void; // 0..100
  mute(): void;
  unMute(): void;
  destroy(): void;
}
interface YTNamespace {
  Player: new (el: HTMLElement, opts: Record<string, unknown>) => YTPlayer;
}
declare global {
  interface Window {
    YT?: YTNamespace;
    onYouTubeIframeAPIReady?: () => void;
  }
}

let ytLoading: Promise<YTNamespace> | null = null;
function loadYouTubeApi(): Promise<YTNamespace> {
  if (window.YT?.Player) return Promise.resolve(window.YT);
  if (!ytLoading) {
    ytLoading = new Promise((resolve, reject) => {
      window.onYouTubeIframeAPIReady = () => resolve(window.YT!);
      const s = document.createElement("script");
      s.src = "https://www.youtube.com/iframe_api"; // YouTube's official player API (allowed by the page's CSP)
      s.onerror = () => {
        ytLoading = null;
        reject(new Error("couldn't load YouTube's player"));
      };
      document.head.appendChild(s);
    });
  }
  return ytLoading;
}

function YouTubePlayer({ ref, videoId, startAt, volume, muted, onTime, onDuration, onPlaying, onFail }:
  { ref: Ref<PlayerHandle>; videoId: string; startAt: number; volume: number; muted: boolean;
    onTime: (t: number) => void; onDuration: (d: number) => void; onPlaying: (p: boolean) => void;
    onFail: (r: string) => void }) {
  const host = useRef<HTMLDivElement>(null);
  const player = useRef<YTPlayer | null>(null);
  const ready = useRef(false);
  // The latest volume, for onReady (which fires after the first render).
  const sound = useRef({ volume, muted });
  sound.current = { volume, muted };

  const applySound = () => {
    const p = player.current;
    if (!ready.current || !p) return;
    p.setVolume(Math.round(sound.current.volume * 100));
    if (sound.current.muted) p.mute();
    else p.unMute();
  };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(applySound, [volume, muted]);

  useImperativeHandle(ref, () => ({
    time: () => (ready.current ? player.current!.getCurrentTime() : startAt),
    seek: (t) => ready.current && player.current!.seekTo(Math.max(0, t), true),
    play: () => ready.current && player.current!.playVideo(),
    pause: () => ready.current && player.current!.pauseVideo(),
    paused: () => !ready.current || player.current!.getPlayerState() !== 1,
    setRate: (r) => ready.current && player.current!.setPlaybackRate(Math.min(2, r)),
  }));

  useEffect(() => {
    let cancelled = false;
    let poll = 0;
    const el = document.createElement("div");
    host.current?.appendChild(el);
    loadYouTubeApi()
      .then((YT) => {
        if (cancelled) return;
        player.current = new YT.Player(el, {
          host: "https://www.youtube-nocookie.com",
          videoId,
          width: "100%",
          height: "100%",
          playerVars: { start: Math.floor(startAt), rel: 0, playsinline: 1, origin: location.origin },
          events: {
            onReady: () => {
              ready.current = true;
              applySound();
              onDuration(player.current!.getDuration());
              poll = window.setInterval(() => onTime(player.current!.getCurrentTime()), 50);
            },
            onStateChange: (e: { data: number }) => onPlaying(e.data === 1),
            onError: (e: { data: number }) => onFail(`YouTube's player refused this video (error ${e.data}).`),
          },
        });
      })
      .catch((e: Error) => onFail(e.message));
    return () => {
      cancelled = true;
      clearInterval(poll);
      ready.current = false;
      player.current?.destroy();
      player.current = null;
      el.remove();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [videoId]);

  return <div className="player-box player-embed" ref={host} />;
}

// ---------------------------------------------------------------------------
// Tier 3: thumbnail + typed timestamps (always works)

function ThumbPlayer({ ref, thumbnail, startAt, onTime, note }:
  { ref: Ref<PlayerHandle>; thumbnail: string | null; startAt: number; onTime: (t: number) => void; note?: string }) {
  const t = useRef(startAt);
  useImperativeHandle(ref, () => ({
    time: () => t.current,
    seek: (v) => {
      t.current = Math.max(0, v);
      onTime(t.current);
    },
    play: () => undefined,
    pause: () => undefined,
    paused: () => true,
    setRate: () => undefined,
  }));
  useEffect(() => onTime(t.current), [onTime]);
  return (
    <div className="player-box player-thumb">
      {thumbnail ? <img src={thumbnail} alt="" /> : <div className="player-overlay"><span>No preview</span></div>}
      <div className="player-note">{note ?? "No playable preview for this link. Set the in/out points with the timeline or type the times."}</div>
    </div>
  );
}
