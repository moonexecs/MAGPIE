// The Home screen's smart box: what did the user paste or drop, and which
// tool should take it? Pure functions, tested by frontend/tests/home.test.ts.
//
//   a link to YouTube / Twitch / TikTok / X / Instagram / SoundCloud -> the Downloader
//   several links                                        -> the Downloader (as a list)
//   any other web page                                   -> offer the Website Ripper (images or design)
//   several links, none of them to those six sites      -> an error, nothing opens
//   file paths (typed, or "Copy as path" from Explorer)  -> registered, then routeFiles()
//   dropped / browsed files: videos -> "Trim or Convert?"; pictures and audio -> the Converter

import { isUnsupported } from "./linkLogic.ts";           // .ts: node --test runs this file as is
import { detectPlatform, splitUrls } from "./util.ts";
import type { HistoryEntry, ToolTab } from "./types";

export type PasteKind =
  | { kind: "empty" }
  | { kind: "video"; url: string; platform: string }
  | { kind: "links"; urls: string[] }
  | { kind: "unsupported"; urls: string[] }
  | { kind: "page"; url: string }
  | { kind: "paths"; paths: string[] }
  | { kind: "unknown"; text: string };

/** A Windows path: "D:\…", optionally in the quotes Explorer's "Copy as path" adds. */
function asPath(line: string): string | null {
  const t = line.trim().replace(/^"(.*)"$/, "$1").trim();
  return /^[a-zA-Z]:[\\/]/.test(t) ? t : null;
}

/** A bare site name like "example.com/page" (no scheme). */
function bareSite(text: string): boolean {
  return /^(www\.)?[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}(:\d+)?([/?#]\S*)?$/i.test(text);
}

export function classifyPaste(raw: string): PasteKind {
  const text = raw.trim();
  if (!text) return { kind: "empty" };
  const lines = text.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
  const paths = lines.map(asPath);
  if (paths.every((p) => p)) return { kind: "paths", paths: paths as string[] };
  let urls = splitUrls(text);
  if (!urls.length && !/\s/.test(text) && bareSite(text)) urls = [`https://${text}`];
  if (urls.length > 1) return urls.every(isUnsupported) ? { kind: "unsupported", urls } : { kind: "links", urls };
  if (urls.length === 1) {
    const p = detectPlatform(urls[0]);
    if (p && p.id !== "other") return { kind: "video", url: urls[0], platform: p.name };
    return { kind: "page", url: urls[0] };
  }
  return { kind: "unknown", text };
}

export interface FileLike { id: string; name: string; kind: string; error: string | null }

export type FileRoute =
  | { kind: "none" }
  | { kind: "converter"; files: FileLike[] }                         // pictures / audio only
  | { kind: "choose"; videos: FileLike[]; others: FileLike[] };      // videos: Trim or Convert?

/** Where dropped or browsed files go. Files MAGPIE can't read are left out (the caller shows why). */
export function routeFiles(files: FileLike[]): FileRoute {
  const ok = files.filter((f) => !f.error && (f.kind === "video" || f.kind === "image" || f.kind === "audio"));
  const videos = ok.filter((f) => f.kind === "video");
  const others = ok.filter((f) => f.kind !== "video");
  if (videos.length) return { kind: "choose", videos, others };
  if (others.length) return { kind: "converter", files: others };
  return { kind: "none" };
}

/** "2 videos", "1 picture", "3 files" */
export function countLabel(files: FileLike[]): string {
  const n = files.length;
  const kinds = new Set(files.map((f) => f.kind));
  const word = kinds.size !== 1 ? "file" : kinds.has("video") ? "video" : kinds.has("image") ? "picture" : kinds.has("audio") ? "audio file" : "file";
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

/** Unix seconds -> "just now", "5 min ago", "3 h ago", "yesterday", "4 days ago", else a date. */
export function timeAgo(ts: number | null | undefined, now: number = Date.now() / 1000): string {
  if (!ts) return "";
  const s = Math.max(0, now - ts);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  if (s < 2 * 86400) return "yesterday";
  if (s < 7 * 86400) return `${Math.floor(s / 86400)} days ago`;
  return new Date(ts * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

/** The tool a History row came from, as a tab. */
export function toolTab(e: Pick<HistoryEntry, "tool">): ToolTab {
  return e.tool === "converter" ? "converter" : e.tool === "trimmer" ? "trimmer" : e.tool === "ripper" ? "ripper"
    : e.tool === "design" ? "design" : e.tool === "touchup" ? "touchup" : "downloader";
}

/** What "again" can open for a Touch Up row: the original picture, or for a pasted one (it has no
 *  original) the saved result; null when neither is there, so nothing is offered. */
export function editAgain(e: Pick<HistoryEntry, "url" | "path" | "exists" | "status">): "original" | "saved" | null {
  if (e.url) return "original";
  return e.status === "done" && e.exists && e.path ? "saved" : null;
}

/** The "Again" button's words for a History row; null = there is nothing to open again. */
export function againLabel(e: Pick<HistoryEntry, "tool" | "url" | "path" | "exists" | "status">): string | null {
  if (e.tool === "touchup" && editAgain(e) !== "original") return editAgain(e) && "Edit saved picture";
  return e.tool === "converter" ? "Convert again" : e.tool === "ripper" || e.tool === "design" ? "Scan again"
    : e.tool === "touchup" ? "Edit again" : "Trim again";
}

/** One line under a recent row: "Download · MP4 · 5 min ago". */
export function recentLine(e: Pick<HistoryEntry, "tool" | "status" | "options" | "preset" | "finished" | "created">,
                           now?: number): string {
  const verb = { downloader: "Downloaded", converter: "Converted", trimmer: "Trimmed", ripper: "Saved images",
                 design: "Exported a design", touchup: "Edited a picture" }[e.tool] ?? "Done";
  const what = e.status === "error" ? "Failed" : e.tool === "ripper" && e.options?.count
    ? `${e.options.count} image${e.options.count === 1 ? "" : "s"} saved`
    : e.tool === "design" && e.options?.count ? `Design: ${e.options.count} file${e.options.count === 1 ? "" : "s"} exported` : verb;
  return [what, timeAgo(e.finished ?? e.created, now)].filter(Boolean).join(" · ");
}
