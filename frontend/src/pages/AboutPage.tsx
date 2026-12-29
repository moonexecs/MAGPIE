// About MAGPIE: version, what's new, privacy, fair use, the data folder and the
// open-source parts it is built from. Everything comes from /api/about (backend about.py);
// links open in the default browser through the server, which only opens links it listed.

import { useEffect, useState } from "react";
import { api, ApiError } from "../api";
import logoUrl from "../assets/logo-64.png";
import { PageHeader } from "./PageHeader";

interface Release { version: string; title: string; notes: string[] }
interface Notice { name: string; kind: "program" | "python" | "web"; license: string; url: string; use: string; note?: string; version: string }
interface About { version: string; data_dir: string; releases: Release[]; notices: Notice[] }

const KINDS: { kind: Notice["kind"]; title: string }[] = [
  { kind: "program", title: "Programs MAGPIE runs" },
  { kind: "python", title: "Python packages" },
  { kind: "web", title: "In the window" },
];

interface Props {
  onBack: () => void;
  onShowWelcome: () => void;
}

export function AboutPage({ onBack, onShowWelcome }: Props) {
  const [about, setAbout] = useState<About | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    api<About>("/api/about").then(setAbout).catch((e: ApiError) => setErr(e.body.message));
  }, []);

  async function open(what: "data" | "notices" | "url", url?: string) {
    setErr(null);
    try {
      await api("/api/about/open", url ? { what, url } : { what });
    } catch (e) {
      setErr((e as ApiError).body.message);
    }
  }

  const [latest, ...older] = about?.releases ?? [];

  return (
    <section className="page">
      <PageHeader title="About MAGPIE" onBack={onBack} />
      {err && <div className="banner error inline" role="alert">{err}<button className="icon" aria-label="Dismiss" title="Dismiss" onClick={() => setErr(null)}>✕</button></div>}
      <div className="page-body">
        <div className="about">
          <div className="about-hero card">
            <img src={logoUrl} alt="" />
            <div>
              <h3>MAGPIE <span className="muted about-version">{about?.version ?? "…"}</span></h3>
              <p className="muted">Download, convert and trim clips and save images: all on your own computer.</p>
            </div>
          </div>

          <div className="settings-grid">
            <section className="card settings-section" aria-labelledby="about-privacy">
              <h3 id="about-privacy">Privacy</h3>
              <ul className="about-list">
                <li>No account, no ads, no tracking, no analytics.</li>
                <li>MAGPIE only goes online to fetch the links you paste, and to check for updates once a day at most: PyPI for the download engine and GitHub for MAGPIE itself (turn either off in Settings).</li>
                <li>Its local server only answers this window (127.0.0.1, with a per-launch key).</li>
                <li>Logins you set up are read by the download engine only; their contents are never shown or logged.</li>
              </ul>
            </section>

            <section className="card settings-section" aria-labelledby="about-fair">
              <h3 id="about-fair">Use it fairly</h3>
              <ul className="about-list">
                <li>Only download, convert or save what you have the right to use: your own work, material that is licensed to you, or what the law allows where you live.</li>
                <li>Many sites' terms don't allow downloading. You are responsible for how you use what you save.</li>
                <li>MAGPIE never gets around paywalls, DRM, logins or bot checks.</li>
              </ul>
            </section>

            <section className="card settings-section" aria-labelledby="about-data">
              <h3 id="about-data">Your data</h3>
              <p className="note">Settings, history, logs and temporary files are kept in</p>
              <code className="inline about-path">{about?.data_dir ?? "…"}</code>
              <div className="row-buttons">
                <button onClick={() => void open("data")}>Open data folder</button>
                <button onClick={onShowWelcome}>Show the welcome again</button>
              </div>
            </section>

            {latest && (
              <section className="card settings-section" aria-labelledby="about-new">
                <h3 id="about-new">What's new in {latest.version}</h3>
                <ReleaseNotes r={latest} />
                {older.length > 0 && (
                  <details className="about-older">
                    <summary>Earlier versions</summary>
                    {older.map((r) => (
                      <div key={r.version} className="about-release">
                        <div className="about-release-title"><b>{r.version}</b> · {r.title}</div>
                        <ReleaseNotes r={r} />
                      </div>
                    ))}
                  </details>
                )}
              </section>
            )}
          </div>

          <section className="card settings-section about-notices" aria-labelledby="about-oss">
            <div className="about-notices-head">
              <h3 id="about-oss">Open-source parts</h3>
              <button className="small" onClick={() => void open("notices")}>Open THIRD-PARTY-NOTICES.txt</button>
            </div>
            <p className="note">MAGPIE itself is free software under the GNU GPL v3; its source code is at github.com/moonexecs/MAGPIE.</p>
            <p className="note">MAGPIE is built from these projects. Each keeps its own licence; the links lead to their licence text and source code.</p>
            {KINDS.map(({ kind, title }) => {
              const rows = (about?.notices ?? []).filter((n) => n.kind === kind);
              if (!rows.length) return null;
              return (
                <table key={kind} className="about-table">
                  <caption>{title}</caption>
                  <thead>
                    <tr><th scope="col">Name</th><th scope="col">Version</th><th scope="col">Licence</th><th scope="col">What it does</th></tr>
                  </thead>
                  <tbody>
                    {rows.map((n) => (
                      <tr key={n.name}>
                        <td>
                          <button className="link-like about-link" onClick={() => void open("url", n.url)}
                                  title={`Open ${n.url} in your browser`}>{n.name}</button>
                        </td>
                        <td className="muted">{n.version || "—"}</td>
                        <td>{n.license}</td>
                        <td className="muted">{n.use}{n.note ? <><br />{n.note}</> : null}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              );
            })}
          </section>
        </div>
      </div>
    </section>
  );
}

function ReleaseNotes({ r }: { r: Release }) {
  return (
    <ul className="about-list">
      {r.notes.map((n) => <li key={n}>{n}</li>)}
    </ul>
  );
}
