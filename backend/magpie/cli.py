"""
Command-line entry point (useful for testing the engine without the UI).

    python -m magpie.cli diagnose
    python -m magpie.cli info <url>
    python -m magpie.cli download <url> [--in 1:00] [--out-point 1:30]
                                     [--preset h264|original|h264_pcm|dnxhr_sq|dnxhr_hq|wav|mp3|m4a]
                                     [--quality best|2160|1440|1080|720|480]
                                     [--trim precise|fast] [--dest DIR] [--no-cover]
    python -m magpie.cli download <url> --audio      (the default audio preset, WAV)

Without --in/--out-point the whole video is downloaded.
"""
from __future__ import annotations

import argparse
import logging
import sys
import time

from . import config, diagnostics
from .engine import tools as toolmod
from .engine import presets
from .engine.platforms import detect_platform, parse_timecode, playlist_kind
from .engine.sections import ClipRequest, download_clip
from .engine.ytdl import EngineError, extract, summarize


def _human_bytes(n: float | None) -> str:
    if not n:
        return "?"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def cmd_diagnose(_args) -> int:
    d = diagnostics.collect()
    print(diagnostics.as_text(d))
    return 0 if (d["ffmpeg"] and d["deno"] and d.get("js_runtime_detected") and d.get("ejs_detected")) else 1


def cmd_info(args) -> int:
    settings = config.load_settings()
    t = toolmod.find_tools(settings.get("ffmpeg_path"), settings.get("deno_path"))
    p = detect_platform(args.url)
    pk = playlist_kind(args.url)
    print(f"Platform: {p.name}{'' if p.supported else ' (untested)'}   playlist={pk.is_playlist} video+list={pk.video_with_list}")
    try:
        info = extract(args.url, t, settings, flat_playlist=pk.is_playlist)
    except EngineError as e:
        print(f"ERROR [{e.err.code}]: {e.err.message}\n  detail: {e.err.detail}")
        return 2
    if info.get("_type") == "playlist":
        entries = list(info.get("entries") or [])
        print(f"Playlist: {info.get('title')}  ({len(entries)} entries)")
        for i, ent in enumerate(entries[:10], 1):
            print(f"  {i:>3}. {ent.get('title')}  [{ent.get('duration')}s]")
        return 0
    s = summarize(info, args.url)
    print(f"Title:    {s['title']}\nUploader: {s['uploader']}\nDuration: {s['duration']} s"
          f"\nStart t=: {s['start_time']}\nHas audio: {s['has_audio']}")
    print("Variants:")
    for v in s["variants"]:
        print(f"  {v['p']:>5}p  ({v['width']}x{v['height']})  {v['fps'] or '?':>6} fps  {v['codec'] or 'unknown':<7}  ~{(v.get('tbr') or 0):.0f} kbps")
    return 0


def _timecode_arg(text: str | None) -> float | None:
    if text is None:
        return None
    t = parse_timecode(text)
    if t is None:
        raise SystemExit(f"Can't read the timecode {text!r}. Use 83.5, 1:23 or 1:23:45.250.")
    return t


def cmd_download(args) -> int:
    settings = config.load_settings()
    t = toolmod.find_tools(settings.get("ffmpeg_path"), settings.get("deno_path"))
    preset = args.preset or (settings.get("audio_preset") if args.audio else settings.get("video_preset"))
    req = ClipRequest(
        url=args.url, preset=preset, quality=args.quality or settings.get("quality") or "best",
        start=_timecode_arg(args.in_point), end=_timecode_arg(args.out_point),
        trim=args.trim or settings.get("trim_mode") or "precise", dest=args.dest,
        embed_thumbnail=False if args.no_cover else None,
    )
    last = [0.0, ""]

    def progress(ev):
        now = time.monotonic()
        stage = ev.get("stage")
        # Print every stage change, and running progress at most twice a second.
        if stage == last[1] and ev.get("status") == "running" and now - last[0] < 0.5:
            return
        last[0], last[1] = now, stage
        pct = f"{ev['percent']:5.1f}%" if ev.get("percent") is not None else "     "
        if stage == "download":
            print(f"  [download] {pct}  {_human_bytes(ev.get('downloaded_bytes'))}"
                  f"  @ {_human_bytes(ev.get('speed'))}/s", flush=True)
        elif stage == "convert":
            print(f"  [convert]  {pct}  {ev.get('label') or ''}  out={_human_bytes(ev.get('out_bytes'))}"
                  f"  speed={ev.get('speed') or '?'}", flush=True)
        elif stage in ("prepare", "finalize"):
            print(f"  [{stage}] {ev.get('label')}", flush=True)

    t0 = time.monotonic()
    try:
        r = download_clip(req, t, settings, progress=progress)
    except EngineError as e:
        print(f"ERROR [{e.err.code}]: {e.err.message}\n  detail: {e.err.detail}")
        return 2
    except ValueError as e:          # unknown preset / quality
        print(f"ERROR: {e}")
        return 2
    took = time.monotonic() - t0
    print(f"Saved:   {r.path}  ({_human_bytes(r.path.stat().st_size)})")
    print(f"Method:  {r.method}   encoder: {r.encoder or '-'}   formats: {'+'.join(r.formats)}   "
          f"cover art: {'yes' if r.cover else 'no'}   took {took:.1f} s")
    print(f"Tags:    {r.tags}")
    for w in r.warnings:
        print(f"Note:    {w}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="magpie")
    parser.add_argument("-v", "--verbose", action="store_true", help="show yt-dlp debug output (redacted)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("diagnose", help="show versions and check the engine").set_defaults(fn=cmd_diagnose)
    p = sub.add_parser("info", help="fetch info for a link (no download)")
    p.add_argument("url")
    p.set_defaults(fn=cmd_info)
    p = sub.add_parser("download", help="download a section (or the whole video) in a preset")
    p.add_argument("url")
    p.add_argument("--in", dest="in_point", metavar="TIME", help="in-point, e.g. 1:00 or 60.5")
    p.add_argument("--out-point", dest="out_point", metavar="TIME", help="out-point, e.g. 1:30")
    p.add_argument("--preset", choices=[*presets.PRESETS, *presets.ALIASES], help="output preset (default: settings)")
    p.add_argument("--quality", choices=list(presets.QUALITIES), help="short-side resolution limit")
    p.add_argument("--trim", choices=["precise", "fast"], help="only changes the Original preset")
    p.add_argument("--dest", help="output folder (default: settings or Videos\\MAGPIE)")
    p.add_argument("--audio", action="store_true", help="use the default audio preset (WAV)")
    p.add_argument("--no-cover", action="store_true", help="don't embed the thumbnail as cover art")
    p.set_defaults(fn=cmd_download)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING,
                        format="%(levelname)s %(message)s")
    # Console output on Windows can be cp1252; titles often contain emoji.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
