// Settings: folders and names, downloads and batches,
// the download archive, the Image Ripper's limits, logins (cookies), the window, the engine channel.
//
// Toggles and lists save at once; text fields save when you leave them (Enter too).
// "← Back" or Esc returns to the main screen.

import { useEffect, useState, type ReactNode } from "react";
import { api, ApiError } from "../api";
import type { AppState, CookieChoice, RipperSettings, Settings } from "../types";
import { RIPPER_DEFAULTS } from "../ripperLogic";
import { PLATFORM_NAMES } from "../util";
import { PageHeader } from "./PageHeader";
import { chooseCookieFile, chooseFolder } from "../pickers";
import { askConfirm } from "../components/ConfirmDialog";
import { showWelcome } from "../welcome";

interface Props {
  state: AppState;
  settings: Settings;
  save: (patch: Partial<Settings>) => Promise<Settings>;
  onBack: () => void;
  onEngine: () => void;
}

/** The choices of a select, plus the current value when it isn't one of them. */
function withValue(list: number[], v: number): number[] {
  return list.includes(v) ? list : [...list, v].sort((a, b) => a - b);
}

function Section({ title, children, hint }: { title: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <section className="card settings-section">
      <h3>{title}</h3>
      {hint && <div className="note">{hint}</div>}
      {children}
    </section>
  );
}

function Toggle({ label, hint, checked, onChange }: { label: string; hint?: string; checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className="check setting-check">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      <span>{label}{hint && <span className="note block">{hint}</span>}</span>
    </label>
  );
}

/** A text field that saves on blur / Enter, and shows the server's refusal under it. */
function TextSetting({ label, value, placeholder, onSave, mono, children }: {
  label: string; value: string; placeholder?: string; mono?: boolean;
  onSave: (v: string) => Promise<unknown>; children?: ReactNode;
}) {
  const [text, setText] = useState(value);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => setText(value), [value]);
  async function commit() {
    if (text === value) return;
    try {
      await onSave(text);
      setErr(null);
    } catch (e) {
      setErr((e as ApiError).body.message);
    }
  }
  return (
    <label className="field">
      <span className="field-label">{label}</span>
      <div className="folder-row">
        <input type="text" className={mono ? "mono" : ""} value={text} placeholder={placeholder} spellCheck={false}
               onChange={(e) => setText(e.target.value)} onBlur={() => void commit()}
               onKeyDown={(e) => e.key === "Enter" && void commit()} />
        {children}
      </div>
      {err && <span className="note warn">{err}</span>}
    </label>
  );
}

export function SettingsPage({ state, settings, save, onBack, onEngine }: Props) {
  const [pickErr, setPickErr] = useState<string | null>(null);
  const [sample, setSample] = useState<{ name: string; subfolder: string } | null>(null);
  const [archive, setArchive] = useState<{ count: number; lines: string[]; backup: boolean } | null>(null);
  const [showArchive, setShowArchive] = useState(false);
  const [cookieErr, setCookieErr] = useState<Record<string, string>>({});
  const [askPath, setAskPath] = useState<Record<string, boolean>>({}); // "cookies.txt" chosen, path not saved yet
  const platforms = state.cookie_platforms;

  const set = (patch: Partial<Settings>) => save(patch).catch((e: ApiError) => setPickErr(e.body.message));
  const rip: RipperSettings = { ...RIPPER_DEFAULTS, ...(settings.ripper ?? {}) };
  const setRip = (patch: Partial<RipperSettings>) => void set({ ripper: { ...rip, ...patch } });

  // Example file name for the templates (a made-up video, 1:23 to 1:53).
  useEffect(() => {
    let live = true;
    api<{ name: string; subfolder: string }>("/api/filename", { sample: true })
      .then((r) => live && setSample(r))
      .catch(() => live && setSample(null));
    return () => { live = false; };
  }, [settings.filename_template, settings.subfolder_template]);

  function loadArchive() {
    api<{ count: number; lines: string[]; backup: boolean }>("/api/archive").then(setArchive).catch(() => setArchive(null));
  }
  useEffect(loadArchive, [settings.use_archive]);

  async function clearArchive() {
    if (!archive?.count) return;
    if (!(await askConfirm(`Empty the download archive (${archive.count} videos)? Batches will download those videos again. The old list is kept once as archive.txt.bak.`,
                           { ok: "Empty archive", danger: true }))) return;
    await api("/api/archive/clear", {}).catch((e: ApiError) => setPickErr(e.body.message));
    loadArchive();
  }

  async function browse(start: string | null): Promise<string | null> {
    try {
      return await chooseFolder(start);
    } catch (e) {
      setPickErr((e as ApiError).body.message);
      return null;
    }
  }

  // --- logins ---
  const cookies = settings.cookies ?? {};
  async function setCookie(pid: string, choice: CookieChoice) {
    const next: Record<string, CookieChoice> = { ...cookies, [pid]: choice };
    try {
      await save({ cookies: next });
      setCookieErr((m) => ({ ...m, [pid]: "" }));
      if (choice.mode === "file") setAskPath((m) => ({ ...m, [pid]: false }));
    } catch (e) {
      setCookieErr((m) => ({ ...m, [pid]: (e as ApiError).body.message }));
    }
  }
  async function pickCookieFile(pid: string) {
    try {
      const path = await chooseCookieFile();
      if (path) await setCookie(pid, { mode: "file", path });
    } catch (e) {
      setCookieErr((m) => ({ ...m, [pid]: (e as ApiError).body.message }));
    }
  }

  const dirs = settings.platform_dirs ?? {};

  return (
    <section className="page">
      <PageHeader title="Settings" onBack={onBack} />
      {pickErr && <div className="banner warn inline">{pickErr}<button className="icon" title="Dismiss" aria-label="Dismiss" onClick={() => setPickErr(null)}>✕</button></div>}
      <div className="page-body settings-grid">
        <Section title="Folders and file names">
          <TextSetting label="Default download folder" value={settings.download_dir ?? ""} placeholder={state.suggested_download_dir}
                       onSave={(v) => save({ download_dir: v.trim() ? v.trim() : null })}>
            {state.desktop && <button onClick={async () => { const p = await browse(settings.download_dir); if (p) void set({ download_dir: p }); }}>Browse…</button>}
          </TextSetting>
          <Toggle label="Ask where to save every time" hint="The folder dialog opens when you press Download (in the MAGPIE window)."
                  checked={!!settings.ask_every_time} onChange={(v) => void set({ ask_every_time: v })} />
          <div className="field-label">Per-platform folders <span className="muted">(single downloads; empty = the default folder)</span></div>
          <div className="platform-dirs">
            {platforms.map((pid) => (
              <TextSetting key={pid} label={PLATFORM_NAMES[pid] ?? pid} value={dirs[pid] ?? ""} placeholder="(default folder)"
                           onSave={(v) => save({ platform_dirs: { ...dirs, [pid]: v.trim() } })}>
                {state.desktop && <button onClick={async () => { const p = await browse(dirs[pid] || settings.download_dir); if (p) void set({ platform_dirs: { ...dirs, [pid]: p } }); }}>Browse…</button>}
              </TextSetting>
            ))}
          </div>
          <TextSetting label="Subfolder template" mono value={settings.subfolder_template ?? ""} placeholder="e.g. {platform}/{uploader}"
                       onSave={(v) => save({ subfolder_template: v })} />
          <TextSetting label="File name template" mono value={settings.filename_template}
                       onSave={(v) => save({ filename_template: v })} />
          <div className="name-preview" title="An example: a YouTube video, 1:23 to 1:53, as MP4">
            {sample ? `${sample.subfolder ? sample.subfolder + "\\" : ""}${sample.name}` : "…"}
          </div>
          <div className="note">Fields: {"{title} {uploader} {platform} {in} {out} {date} {id} {ext} {quality} {preset} {playlist_title} {playlist_index}"}. Names are made safe for Windows; a taken name gets a number, nothing is overwritten.</div>
          <TextSetting label="Trimmer file name template" mono value={settings.trim_template ?? "{name} (trim {in}-{out}).{ext}"}
                       onSave={(v) => save({ trim_template: v })} />
          <div className="note">For clips from the Trimmer. Fields: {"{name} {in} {out} {ext} {preset}"} ({"{name}"} is the original's name). Saved next to the original unless you pick a folder; nothing is overwritten.</div>
          <Toggle label="Embed the thumbnail as cover art" hint="MP3, M4A, MP4 and Original. Never on the Resolve .mov presets or WAV."
                  checked={!!settings.embed_thumbnail} onChange={(v) => void set({ embed_thumbnail: v })} />
        </Section>

        <Section title="Downloads and batches">
          <div className="row two">
            <label className="field">
              <span className="field-label">Downloads at a time</span>
              <select value={settings.concurrency} onChange={(e) => void set({ concurrency: Number(e.target.value) })}>
                {[1, 2, 3, 4, 5, 6].map((n) => <option key={n} value={n}>{n}{n === 2 ? " (default)" : ""}</option>)}
              </select>
            </label>
            <label className="field">
              <span className="field-label">Pause between batch items</span>
              <select value={settings.batch_delay_seconds} onChange={(e) => void set({ batch_delay_seconds: Number(e.target.value) })}>
                {[0, 1, 3, 5, 10, 20, 30, 60].map((n) => <option key={n} value={n}>{n} s{n === 3 ? " (default)" : ""}</option>)}
              </select>
            </label>
          </div>
          <div className="note">YouTube items never run more than 2 at once, whatever this says. A pause between items keeps sites from rate-limiting you.</div>
          <Toggle label="Try YouTube over IPv4 first" hint="When YouTube refuses with its bot check, MAGPIE switches to another route by itself and remembers it. Off: IPv6 is tried first."
                  checked={settings.youtube_ipv4 !== false} onChange={(v) => void set({ youtube_ipv4: v })} />
          <div className="field-label">Playlists</div>
          <Toggle label="Save into a folder named after the playlist" checked={!!settings.batch_playlist_subfolder}
                  onChange={(v) => void set({ batch_playlist_subfolder: v })} />
          <Toggle label="Number the files (01 - Title …)" checked={!!settings.batch_index_prefix}
                  onChange={(v) => void set({ batch_index_prefix: v })} />
          <Toggle label="Keep playlist order" hint="Items download in playlist order and the numbers are the playlist positions. Off: the order you ticked, numbered 1, 2, 3…"
                  checked={!!settings.batch_keep_order} onChange={(v) => void set({ batch_keep_order: v })} />
          <div className="field-label">Skip duplicates</div>
          <Toggle label="Skip videos already downloaded (download archive)" hint="Batches skip videos in the archive; trimmed items are never skipped. Every finished download is added."
                  checked={!!settings.use_archive} onChange={(v) => void set({ use_archive: v })} />
          <div className="row-buttons">
            <span className="muted">{archive ? `${archive.count} ${archive.count === 1 ? "video" : "videos"} in data\\archive.txt` : "…"}</span>
            <button className="small" onClick={() => { setShowArchive((s) => !s); loadArchive(); }}>{showArchive ? "Hide list" : "View"}</button>
            <button className="small" onClick={() => void clearArchive()} disabled={!archive?.count}>Clear…</button>
          </div>
          {showArchive && archive && (
            <pre className="archive-list" aria-label="Download archive">{archive.lines.length ? archive.lines.join("\n") : "(empty)"}</pre>
          )}
          {archive?.backup && <div className="note">The list before the last “Clear” is kept as data\archive.txt.bak.</div>}
        </Section>

        <Section title="Website Ripper: images" hint="Limits for one scan. A page with more images, or bigger ones, stops at the limit and says so.">
          <div className="row two">
            <label className="field">
              <span className="field-label">Largest image</span>
              <select value={rip.max_image_mb} onChange={(e) => setRip({ max_image_mb: Number(e.target.value) })}>
                {withValue([5, 10, 25, 50, 100, 250, 500], rip.max_image_mb).map((n) => <option key={n} value={n}>{n} MB{n === 25 ? " (default)" : ""}</option>)}
              </select>
            </label>
            <label className="field">
              <span className="field-label">Images per scan</span>
              <select value={rip.max_images} onChange={(e) => setRip({ max_images: Number(e.target.value) })}>
                {withValue([100, 250, 500, 1000, 2000, 5000], rip.max_images).map((n) => <option key={n} value={n}>{n}{n === 500 ? " (default)" : ""}</option>)}
              </select>
            </label>
          </div>
          <div className="row two">
            <label className="field">
              <span className="field-label">All images of a scan together</span>
              <select value={rip.max_total_mb} onChange={(e) => setRip({ max_total_mb: Number(e.target.value) })}>
                {withValue([250, 500, 1000, 2000, 5000, 10000, 20000], rip.max_total_mb).map((n) => <option key={n} value={n}>{n >= 1000 ? `${n / 1000} GB` : `${n} MB`}{n === 1000 ? " (default)" : ""}</option>)}
              </select>
            </label>
            <div className="field" />
          </div>
          <Toggle label="Look for the full-size version" hint="When the page shows a resized copy (WordPress -300x200, Shopify _400x, Next.js /_next/image, Cloudinary, Wikimedia thumbs…), try the original first."
                  checked={rip.full_size !== false} onChange={(v) => setRip({ full_size: v })} />
          <div className="note">Scanned images wait in data\tmp\ripper until you clear the scan, scan another page or close MAGPIE. Only the page you paste and the images it uses are fetched: never addresses on this computer or your home network, and no cookies are sent.</div>
        </Section>

        <Section title="Logins (cookies)" hint={<>
          Some Instagram and X posts, age-restricted and private videos need a logged-in account. MAGPIE stores only <b>your choice</b> and the <b>file path</b>; it never opens, copies, uploads or logs the cookies. yt-dlp reads them directly when it talks to that one site.
        </>}>
          <div className="cookie-rows">
            {platforms.map((pid) => {
              const c = cookies[pid] ?? { mode: "none" };
              return (
                <div key={pid} className="cookie-row">
                  <span className={"badge small platform-" + pid}>{PLATFORM_NAMES[pid] ?? pid}</span>
                  <select value={askPath[pid] ? "file" : c.mode} aria-label={`Login for ${PLATFORM_NAMES[pid] ?? pid}`}
                          onChange={(e) => {
                            const mode = e.target.value as CookieChoice["mode"];
                            if (mode === "file") {
                              setAskPath((m) => ({ ...m, [pid]: true }));
                              if (state.desktop) void pickCookieFile(pid);
                            } else {
                              setAskPath((m) => ({ ...m, [pid]: false }));
                              void setCookie(pid, { mode });
                            }
                          }}>
                    <option value="none">None (default)</option>
                    <option value="firefox">Use cookies from Firefox</option>
                    <option value="file">Use a cookies.txt file</option>
                  </select>
                  {(c.mode === "file" || askPath[pid]) && (
                    <CookiePath value={c.path ?? ""} desktop={state.desktop} onPick={() => void pickCookieFile(pid)}
                                onSave={(path) => setCookie(pid, { mode: "file", path })} />
                  )}
                  {cookieErr[pid] && <span className="note warn cookie-err">{cookieErr[pid]}</span>}
                </div>
              );
            })}
          </div>
          <div className="note">
            <b>Firefox:</b> log in to the site in Firefox; yt-dlp reads Firefox's cookies when needed.{" "}
            {state.firefox_profile ? "A Firefox profile was found on this computer." : "No Firefox profile was found on this computer."}
          </div>
          <div className="note">
            <b>Chrome and Edge aren't offered:</b> on Windows, yt-dlp generally can't read their cookies any more (Chrome's newer cookie encryption). Firefox works.
          </div>
          <div className="note warn">Use a secondary account if you can: automated downloading on your main account can get it flagged.</div>
        </Section>

        <Section title="Window">
          <label className="field">
            <span className="field-label">Start on</span>
            <select value={settings.start_on === "last" ? "last" : "home"} aria-label="Start on"
                    onChange={(e) => void set({ start_on: e.target.value as "home" | "last" })}>
              <option value="home">Home (default)</option>
              <option value="last">The last tool I used</option>
            </select>
          </label>
          <Toggle label="Watch the clipboard" hint="When you copy a YouTube, Twitch, TikTok, X, Instagram or SoundCloud link, MAGPIE offers to load it. Only links to those sites are looked at; nothing is stored or sent."
                  checked={!!settings.watch_clipboard} onChange={(v) => void set({ watch_clipboard: v })} />
          <Toggle label="Show the welcome message when MAGPIE opens" hint="The thank-you note with the link for bugs and ideas."
                  checked={settings.welcome_message !== false} onChange={(v) => void set({ welcome_message: v })} />
          <div><button onClick={() => void showWelcome().then((never) => never && void set({ welcome_message: false }))}>Show it now</button></div>
          <div className="note">The window remembers its size, position and maximized state. Starting MAGPIE again brings this window to the front.</div>
        </Section>

        <Section title="Download engine">
          <div className="row two">
            <label className="field">
              <span className="field-label">yt-dlp channel</span>
              <select value={settings.update_channel ?? "stable"} onChange={(e) => void set({ update_channel: e.target.value as Settings["update_channel"] })}>
                <option value="stable">Stable (recommended)</option>
                <option value="nightly">Nightly (newest fixes, less tested)</option>
              </select>
            </label>
            <div className="field">
              <span className="field-label">Installed</span>
              <div className="muted pad">{state.update.current ? `yt-dlp ${state.update.current}` : "see Diagnostics"}</div>
            </div>
          </div>
          {state.app_update && (
            <Toggle label="Check GitHub for a new MAGPIE once a day" hint="Only shows a banner with a button to the download page."
                    checked={settings.app_update_check !== false} onChange={(v) => void set({ app_update_check: v })} />
          )}
          <Toggle label="Check PyPI for a new yt-dlp once a day" hint="Only shows a banner; nothing is installed until you click Update engine."
                  checked={settings.update_check !== false} onChange={(v) => void set({ update_check: v })} />
          <div className="note">Switch to Nightly when a site breaks and stable has no fix yet; switch back any time.</div>
          <div><button onClick={onEngine}>Update engine and diagnostics…</button></div>
        </Section>
      </div>
    </section>
  );
}

function CookiePath({ value, desktop, onPick, onSave }: { value: string; desktop: boolean; onPick: () => void; onSave: (p: string) => Promise<void> }) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  return (
    <div className="folder-row cookie-path">
      <input type="text" value={text} placeholder="D:\Keys\cookies.txt" spellCheck={false} aria-label="cookies.txt path"
             onChange={(e) => setText(e.target.value)} onBlur={() => text !== value && text.trim() && void onSave(text)}
             onKeyDown={(e) => e.key === "Enter" && text.trim() && void onSave(text)} />
      {desktop && <button onClick={onPick}>Browse…</button>}
    </div>
  );
}
