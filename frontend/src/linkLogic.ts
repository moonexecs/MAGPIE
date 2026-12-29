// Which links the Downloader takes: YouTube, Twitch, TikTok, X/Twitter, Instagram and SoundCloud.
// The server refuses anything else before yt-dlp runs (engine/platforms.py); this says so early,
// without asking it. Pure functions, tested by frontend/tests/link.test.ts.

import { detectPlatform } from "./util.ts";   // .ts: node --test runs this file as is
import type { Entry } from "./types";

/** The same words as the server's (backend/tests/test_supported_sites.py compares them). */
export const UNSUPPORTED_NOTE = "MAGPIE can't download from this site yet.";
export const UNSUPPORTED_MESSAGE = UNSUPPORTED_NOTE + " Please use a YouTube, Twitch, TikTok, X, Instagram or SoundCloud link.";

export const SPOTIFY_MESSAGE = "Spotify songs are copy-protected, so MAGPIE can't download them. Try the same song on YouTube or SoundCloud.";

/** Why this link isn't taken. */
export function refusal(url: string): string {
  return /^https?:\/\/([^/]+\.)?spotify\.(com|link)([/:?#]|$)/i.test(url.trim()) ? SPOTIFY_MESSAGE : UNSUPPORTED_MESSAGE;
}

/** A real web link, but not to one of the six sites. (Text that isn't a link is not "unsupported".) */
export function isUnsupported(url: string): boolean {
  return /^https?:\/\//i.test(url.trim()) && detectPlatform(url)?.id === "other";
}

/** The rows of a pasted list. Links from other sites are marked and can't be ticked; the rest are read one by one. */
export function pastedRows(urls: string[]): Entry[] {
  return urls.map((u, i) => {
    const bad = isUnsupported(u);
    return {
      index: i + 1, url: u, title: u, platform: detectPlatform(u)?.id ?? "other",
      status: bad ? "unsupported" : "pending", note: bad ? UNSUPPORTED_NOTE : "",
      ...(bad ? { detail: refusal(u) } : {}),
      selectable: !bad, archived: false, duration: null, thumbnail: null,
    };
  });
}

/** What the link bar shows for links that didn't come from typing (pasted, dropped, sent from Home or History). */
export function barText(urls: string[]): string {
  return urls.map((u) => u.trim()).filter(Boolean).join(" ");
}

/** The paste box's badge while you type. */
export function linkBadge(urls: string[], text: string): { id: string; label: string; title: string } {
  if (urls.length > 1) return { id: "none", label: `${urls.length} links`, title: "Opens as a list" };
  const link = urls[0] ?? text.trim();
  if (link && isUnsupported(link)) return { id: "unsupported", label: "Not supported", title: refusal(link) };
  const p = link ? detectPlatform(link) : null;
  return p && p.id !== "other" ? { id: p.id, label: p.name, title: p.name } : { id: "none", label: "Link", title: "Paste a link" };
}
