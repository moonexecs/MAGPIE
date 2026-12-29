// Small helpers: timecodes, sizes, platform detection (mirrors backend/magpie/engine/platforms.py).

/** "83.5", "1:23", "1:23.5", "1:23:45.250", "1h2m3s" -> seconds, or null. */
export function parseTimecode(input: string): number | null {
  const text = input.trim();
  if (!text) return null;
  if (/^\d+(\.\d+)?$/.test(text)) return parseFloat(text);
  const parts = text.split(":");
  if (parts.length >= 2 && parts.length <= 3 && parts.every((p) => /^\d+(\.\d+)?$/.test(p))) {
    if (parts.slice(0, -1).some((p) => p.includes("."))) return null; // only the last part may have a fraction
    const nums = parts.map(parseFloat);
    if (nums.slice(1).some((n) => n >= 60)) return null;
    return nums.reduce((total, n) => total * 60 + n, 0);
  }
  const m = /^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+(?:\.\d+)?)s?)?$/i.exec(text);
  if (m && (m[1] || m[2] || m[3])) return (+(m[1] ?? 0)) * 3600 + (+(m[2] ?? 0)) * 60 + +(m[3] ?? 0);
  return null;
}

/** 3723.25 -> "1:02:03.250"; 83.5 -> "1:23.500" (ms=false drops the fraction). */
export function formatTimecode(seconds: number | null | undefined, ms = true): string {
  if (seconds == null || !isFinite(seconds)) return "--:--";
  const totalMs = Math.round(Math.max(0, seconds) * 1000);
  const h = Math.floor(totalMs / 3_600_000);
  const m = Math.floor((totalMs % 3_600_000) / 60_000);
  const s = Math.floor((totalMs % 60_000) / 1000);
  const f = totalMs % 1000;
  const base = h ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}` : `${m}:${String(s).padStart(2, "0")}`;
  return ms ? `${base}.${String(f).padStart(3, "0")}` : base;
}

/** Duration for humans: 95 -> "1 min 35 s". */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null || !isFinite(seconds)) return "unknown length";
  if (seconds < 60) return `${seconds.toFixed(seconds < 10 ? 1 : 0)} s`;
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.round(seconds % 60);
  return h ? `${h} h ${m} min` : `${m} min ${s} s`;
}

export function formatBytes(n: number | null | undefined): string {
  if (n == null || !isFinite(n)) return "?";
  if (n < 1e6) return `${Math.max(1, Math.round(n / 1e3))} KB`;
  if (n < 1e9) return `${(n / 1e6).toFixed(n < 1e7 ? 1 : 0)} MB`;
  return `${(n / 1e9).toFixed(2)} GB`;
}

const DOMAINS: [string, string, string[]][] = [
  ["youtube", "YouTube", ["youtube.com", "youtu.be", "youtube-nocookie.com"]],
  ["twitch", "Twitch", ["twitch.tv"]],
  ["tiktok", "TikTok", ["tiktok.com"]],
  ["x", "X / Twitter", ["x.com", "twitter.com"]],
  ["instagram", "Instagram", ["instagram.com"]],
  ["soundcloud", "SoundCloud", ["soundcloud.com"]],
];

export function detectPlatform(url: string): { id: string; name: string } | null {
  let host = "";
  try {
    host = new URL(url.trim()).hostname.toLowerCase();
  } catch {
    return null;
  }
  for (const [id, name, domains] of DOMAINS) {
    if (domains.some((d) => host === d || host.endsWith("." + d))) return { id, name };
  }
  return { id: "other", name: "Other site" };
}

/** All http(s) links in a pasted block of text (one per line, or separated by spaces). */
export function splitUrls(text: string): string[] {
  const seen = new Set<string>();
  for (const token of text.split(/\s+/)) {
    const t = token.trim().replace(/^[<("']+|[>)"',]+$/g, "");
    if (/^https?:\/\/\S+$/i.test(t)) seen.add(t);
  }
  return [...seen];
}

export function clamp(v: number, lo: number, hi: number): number {
  return Math.min(hi, Math.max(lo, v));
}

export const PLATFORM_NAMES: Record<string, string> = Object.fromEntries(DOMAINS.map(([id, name]) => [id, name]));

/** Seconds left -> "about 40 s", "about 3 min", "about 1 h 5 min". */
export function formatEta(seconds: number | null | undefined): string {
  if (seconds == null || !isFinite(seconds)) return "";
  if (seconds < 60) return `about ${Math.max(5, Math.round(seconds / 5) * 5)} s left`;
  if (seconds < 3600) return `about ${Math.round(seconds / 60)} min left`;
  return `about ${Math.floor(seconds / 3600)} h ${Math.round((seconds % 3600) / 60)} min left`;
}

/** Unix seconds -> "19 Dec 2026, 22:44" (local time). */
export function formatDate(ts: number | null | undefined): string {
  if (!ts) return "";
  return new Date(ts * 1000).toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}

/** A segment for humans: "full video" or "1:23 – 1:53". */
export function formatSegment(start: number | null | undefined, end: number | null | undefined): string {
  if (start == null && end == null) return "full video";
  return `${formatTimecode(start ?? 0, false)} – ${end == null ? "end" : formatTimecode(end, false)}`;
}

const MEDIA_EXT = /\.(mp4|mkv|webm|mov|avi|m4v|mp3|m4a|aac|wav|flac|ogg|opus|gif|png|jpe?g|webp|avif|bmp|tiff?)$/i;

/** "clip.mp4" -> "clip"; only a media extension goes ("v1.2 final" stays). */
export function withoutExtension(name: string): string {
  return name.replace(MEDIA_EXT, "");
}

/** A typed file name as a name pattern (braces are plain text in it), or null when nothing was typed. */
export function nameTemplate(typed: string): string | null {
  const name = withoutExtension(typed.trim()).replace(/\s*[\\/:*?"<>|]+\s*/g, " ").trim();
  return name ? name.replace(/\{/g, "{{").replace(/\}/g, "}}") + ".{ext}" : null;
}
