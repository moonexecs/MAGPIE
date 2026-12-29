// "Update engine" and Diagnostics.
//
//   Update engine   yt-dlp from PyPI into MAGPIE's own venv; old -> new version;
//                   stable / nightly channel. Never runs by itself.
//   Diagnostics     versions of yt-dlp, yt-dlp-ejs, ffmpeg, Deno, Python, WebView2;
//                   NVENC; whether yt-dlp sees the JS runtime + challenge solver;
//                   which login mode each platform uses (never paths or cookies).
//   Debug log       the report + recent log lines, with cookies, folders, e-mails and
//                   IP addresses removed: copy it or save it as a .txt.

import { useEffect, useState } from "react";
import { api, ApiError } from "../api";
import type { Settings, UpdateState } from "../types";
import { formatDate, PLATFORM_NAMES } from "../util";
import { PageHeader } from "./PageHeader";

interface Props {
  update: UpdateState;
  settings: Settings;
  desktop: boolean;
  startUpdate: boolean; // opened from an "Update engine" button: start right away
  onStarted: () => void;
  save: (patch: Partial<Settings>) => Promise<Settings>;
  onBack: () => void;
}

type Report = Record<string, unknown> & {
  encoders?: Record<string, boolean>;
  cookies?: Record<string, string>;
  history?: { downloads: number; batches: number };
};

const yes = (v: unknown) => (v ? "yes" : "NO");

export function EnginePage({ update, settings, desktop, startUpdate, onStarted, save, onBack }: Props) {
  const [report, setReport] = useState<Report | null>(null);
  const [running, setRunning] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [log, setLog] = useState<string | null>(null);

  function diagnose() {
    setRunning(true);
    api<{ report: Report }>("/api/diagnostics")
      .then((r) => setReport(r.report))
      .catch((e: ApiError) => setNote(e.body.message))
      .finally(() => setRunning(false));
  }
  useEffect(diagnose, []);

  async function check() {
    setNote(null);
    await api("/api/update/check", {}).catch((e: ApiError) => setNote(e.body.message));
  }
  async function start() {
    setNote(null);
    try {
      await api("/api/update/start", {});
    } catch (e) {
      setNote((e as ApiError).body.message);
    }
  }
  useEffect(() => {
    if (startUpdate) {
      onStarted();
      void start();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [startUpdate]);

  // Re-run the report once an update finishes (it shows the new version).
  useEffect(() => {
    if (update.status === "done") diagnose();
  }, [update.status]);

  async function debugLog(action: "copy" | "save" | "text") {
    try {
      const r = await api<{ text: string; path?: string | null; copied?: boolean }>("/api/diagnostics/log", { action });
      setLog(r.text);
      setNote(action === "copy" ? "Debug log copied (cookies, folders, e-mail and IP addresses removed)." : action === "save" ? (r.path ? `Saved: ${r.path}` : "Not saved.") : null);
    } catch (e) {
      setNote((e as ApiError).body.message);
    }
  }

  const busy = update.status === "updating" || update.status === "checking";
  const rows: [string, string][] = report ? [
    ["yt-dlp", `${report.yt_dlp ?? "?"}${report.yt_dlp_channel ? ` (${report.yt_dlp_channel})` : ""}`],
    ["yt-dlp-ejs (YouTube challenge solver)", String(report.yt_dlp_ejs ?? "NOT INSTALLED")],
    ["JS runtime seen by yt-dlp", `${yes(report.js_runtime_detected)}${report.js_runtimes_line ? ` (${report.js_runtimes_line})` : ""}`],
    ["Challenge solver loaded", `${yes(report.ejs_detected)}${report.ejs_version_loaded ? ` (${report.ejs_version_loaded})` : ""}`],
    ["FFmpeg", String(report.ffmpeg ?? "NOT FOUND")],
    ["ffprobe", String(report.ffprobe ?? "NOT FOUND")],
    ["Deno", String(report.deno ?? "NOT FOUND")],
    ["NVENC (GPU H.264)", report.nvenc_h264 ? "yes: H.264 is encoded on the graphics card" : "no: H.264 uses the CPU (libx264)"],
    ["Encoders", Object.entries(report.encoders ?? {}).map(([k, v]) => `${k} ${v ? "✓" : "✗"}`).join("  ")],
    ["Python", String(report.python ?? "?")],
    ["Edge WebView2", String(report.webview2 ?? "NOT FOUND")],
    ["Starlette / uvicorn / pywebview", `${report.starlette} / ${report.uvicorn} / ${report.pywebview}`],
    ["MAGPIE", String(report.magpie ?? "?")],
    ["Windows", String(report.os ?? "?")],
    ["Logins", Object.entries(report.cookies ?? {}).map(([k, v]) => `${PLATFORM_NAMES[k] ?? k}: ${v}`).join(" · ")],
    ["Firefox profile", report.firefox_profile ? "found" : "not found"],
    ["History", report.history ? `${report.history.downloads} downloads, ${report.history.batches} batches` : "?"],
    ["Download archive", `${report.archive_count ?? 0} videos`],
  ] : [];

  return (
    <section className="page">
      <PageHeader title="Update engine and diagnostics" onBack={onBack} />
      {note && <div className="note history-note">{note}</div>}
      <div className="page-body settings-grid">
        <section className="card settings-section">
          <h3>Update engine</h3>
          <div className="note">Sites change often; a new yt-dlp is usually the fix when downloads start failing. It comes from PyPI and goes into MAGPIE's own folder. Nothing else on your computer changes.</div>
          <div className="update-line">
            <div>
              <div className="field-label">Installed</div>
              <div className="big-version">{update.current ?? (report?.yt_dlp as string) ?? "?"}</div>
            </div>
            <div className="arrow">→</div>
            <div>
              <div className="field-label">Newest {update.channel}</div>
              <div className="big-version">{update.latest ?? "not checked"}</div>
            </div>
          </div>
          <div className={"update-status " + update.status}>
            {update.status === "updating" && <div className="progress"><div className="progress-bar indeterminate" /></div>}
            {update.message || (update.last_check ? `Last checked ${formatDate(update.last_check)}.` : "Not checked yet.")}
          </div>
          <div className="row-buttons">
            <button className="primary" onClick={() => void start()} disabled={busy} title="Install the newest yt-dlp on this channel from PyPI">Update engine</button>
            <button onClick={() => void check()} disabled={busy}>Check for updates</button>
            <select value={settings.update_channel ?? "stable"} disabled={busy} aria-label="Channel"
                    onChange={(e) => void save({ update_channel: e.target.value as Settings["update_channel"] })}>
              <option value="stable">Stable channel</option>
              <option value="nightly">Nightly channel</option>
            </select>
          </div>
          <label className="check">
            <input type="checkbox" checked={settings.update_check !== false} onChange={(e) => void save({ update_check: e.target.checked })} />
            Check once a day when MAGPIE starts (shows a banner; never installs by itself)
          </label>
          {update.output.length > 0 && (
            <details>
              <summary>Details</summary>
              <pre className="archive-list">{update.output.join("\n")}</pre>
            </details>
          )}
          <div className="note">Running downloads must finish first. New downloads use the new version at once; restart MAGPIE to use it for previews too.</div>
        </section>

        <section className="card settings-section">
          <h3>Diagnostics</h3>
          <div className="row-buttons">
            <button onClick={diagnose} disabled={running}>{running ? "Checking…" : "Run again"}</button>
            <button onClick={() => void debugLog("copy")}>Copy debug log</button>
            {desktop && <button onClick={() => void debugLog("save")}>Save debug log…</button>}
            <button className="small" onClick={() => void debugLog("text")}>Show it</button>
          </div>
          {running && !report && <div className="muted">Checking yt-dlp, FFmpeg, Deno and NVENC (a few seconds)…</div>}
          {report && (
            <table className="diag">
              <tbody>
                {rows.map(([k, v]) => (
                  <tr key={k} className={v.startsWith("NO") || v.includes("NOT") ? "bad" : ""}><th>{k}</th><td>{v}</td></tr>
                ))}
              </tbody>
            </table>
          )}
          <div className="note">The debug log leaves out cookies and cookie file paths, your user folder and name, folder names in paths, e-mail and IP addresses, and the private parts of links. Read it before you share it.</div>
          {log && <textarea className="debug-log" readOnly value={log} aria-label="Debug log" />}
        </section>
      </div>
    </section>
  );
}
