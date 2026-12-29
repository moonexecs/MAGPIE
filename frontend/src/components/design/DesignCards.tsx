// The Design Ripper's result cards: Palette · Fonts ·
// Type scale · Contrast · Tokens · Effects · Layout · Brand · Built with.
// Every value has an accessible copy button; previews of the page's own CSS values pass
// designLogic.safePreviewCss first (no url(), so a preview never fetches anything).

import { useState } from "react";
import {
  ROLE_NAMES, breakpointLabel, contrastLabel, fallbackFor, previewColors, previewFamily, rolesLabel,
  safePreviewCss, shareLabel, sizeLabel, spacingLine, splitPalette, usesLabel, variableLabel, weightsLabel,
} from "../../designLogic";
import type { DesignColor, DesignReport, FontFamily, ImageColor, Token } from "../../types";

export type Copy = (text: string, what: string) => void;

const SAMPLE = "The quick brown fox jumps over the lazy dog";

function Card(p: { id: string; title: string; hint?: string; children: React.ReactNode; extra?: React.ReactNode }) {
  return (
    <section className="card ds-card" id={`ds-${p.id}`} aria-labelledby={`ds-${p.id}-h`}>
      <div className="ds-card-head">
        <h2 id={`ds-${p.id}-h`}>{p.title}</h2>
        {p.hint && <span className="muted ds-hint">{p.hint}</span>}
        <span className="spacer" />
        {p.extra}
      </div>
      {p.children}
    </section>
  );
}

function CopyBtn({ text, what, copy, label = "Copy" }: { text: string; what: string; copy: Copy; label?: string }) {
  return <button className="small ghost ds-copy" onClick={() => copy(text, what)} aria-label={`Copy ${what}`} title={`Copy ${text}`}>{label}</button>;
}

// ---- palette --------------------------------------------------------------------------------------

function Swatch({ c, copy, measured }: { c: DesignColor; copy: Copy; measured: boolean }) {
  const uses = usesLabel(c);
  return (
    <div className={"ds-swatch" + (c.in_use ? "" : " css-only")}>
      <button className="ds-chip checker" onClick={() => copy(c.hex, c.hex)} aria-label={`Copy ${c.hex}`}
              title={`Click to copy ${c.hex}`}>
        <span className="ds-chip-fill" style={{ background: c.hex, color: c.label }}>
          <span className="ds-hex">{c.hex.toUpperCase()}</span>
        </span>
      </button>
      <div className="ds-sw-info">
        <div className="ds-sw-line">
          <span className={`chip ds-role r-${c.role.replace(" ", "-")}`}>{ROLE_NAMES[c.role] ?? c.role}</span>
          <span className="muted">{shareLabel(c, measured)}</span>
        </div>
        {uses && <div className="muted ds-small" title={uses}>{uses}</div>}
        {c.vars.length > 0 && <div className="ds-small"><code className="inline" title={c.vars.join(", ")}>{c.vars[0]}</code>{c.vars.length > 1 ? <span className="muted"> +{c.vars.length - 1}</span> : null}</div>}
        <div className="ds-copyrow">
          <button className="link" onClick={() => copy(c.rgb, c.rgb)} aria-label={`Copy ${c.rgb}`}>rgb</button>
          <button className="link" onClick={() => copy(c.hsl, c.hsl)} aria-label={`Copy ${c.hsl}`}>hsl</button>
          {c.alpha < 1 && <span className="muted">{Math.round(c.alpha * 100)} % opaque</span>}
        </div>
      </div>
    </div>
  );
}

function ImageColors({ label, list, copy }: { label: string; list: ImageColor[]; copy: Copy }) {
  return (
    <div className="ds-imgcolors">
      <span className="field-label">{label}</span>
      <div className="ds-imgcolor-row">
        {list.map((c) => (
          <button key={c.hex} className="ds-mini" style={{ background: c.hex, color: c.label, flexGrow: Math.max(1, Math.round(c.share * 20)) }}
                  onClick={() => copy(c.hex, c.hex)} aria-label={`Copy ${c.hex}`} title={`${c.hex} · ${Math.round(c.share * 100)} %`}>
            {c.hex.toUpperCase()}
          </button>
        ))}
      </div>
    </div>
  );
}

export function PaletteCard({ report, copy }: { report: DesignReport; copy: Copy }) {
  const [all, setAll] = useState(false);
  const { main, more, cssOnly } = splitPalette(report.palette.colors);
  const pv = previewColors(report.palette.colors);
  const imgs = report.palette.images;
  const m = report.palette.measured;
  return (
    <Card id="palette" title="Palette"
          hint={report.palette.measured ? "measured on the page: how much of it each colour covers" : "from the CSS; Deep scan measures what's on screen"}
          extra={main.length > 0 && <CopyBtn text={main.map((c) => c.hex).join(" ")} what="the main hex codes" copy={copy} label="Copy all" />}>
      {main.length > 0 && (
        <div className="ds-strips" aria-label="Preview of the main colours">
          <div className="ds-strip" style={{ background: pv.bg, color: pv.text }}>
            <b>Heading text</b> <span style={{ color: pv.muted }}>and quieter text</span>
            <span className="ds-strip-btn" style={{ background: pv.accent, color: readable(pv.accent) }}>Button</span>
            <span style={{ color: pv.accent, textDecoration: "underline" }}>a link</span>
          </div>
          {pv.alt && (
            <div className="ds-strip" style={{ background: pv.alt.bg, color: pv.alt.text }}>
              <b>On the {luminanceWord(pv.alt.bg)} colour</b>
              <span className="ds-strip-btn" style={{ background: pv.alt.accent, color: readable(pv.alt.accent) }}>Button</span>
            </div>
          )}
        </div>
      )}
      {main.length === 0 && <p className="note">No colours found yet.</p>}
      <div className="ds-swatches">{main.map((c) => <Swatch key={c.hex} c={c} copy={copy} measured={m} />)}</div>
      {(more.length > 0 || cssOnly.length > 0) && (
        <button className="link ds-more" onClick={() => setAll(!all)} aria-expanded={all}>
          {all ? "Show only the main colours" : `Show all (${more.length + cssOnly.length} more)`}
        </button>
      )}
      {all && more.length > 0 && <div className="ds-swatches">{more.map((c) => <Swatch key={c.hex} c={c} copy={copy} measured={m} />)}</div>}
      {all && cssOnly.length > 0 && (
        <>
          <div className="field-label ds-sub">Only written in the CSS <span className="muted">(not seen on the page)</span></div>
          <div className="ds-swatches">{cssOnly.slice(0, 120).map((c) => <Swatch key={c.hex} c={c} copy={copy} measured={m} />)}</div>
        </>
      )}
      {(imgs.logo?.length || imgs.hero?.length) ? (
        <div className="ds-imgcolors-wrap">
          {imgs.logo?.length ? <ImageColors label="Logo colours" list={imgs.logo} copy={copy} /> : null}
          {imgs.hero?.length ? <ImageColors label="Main picture colours" list={imgs.hero} copy={copy} /> : null}
        </div>
      ) : null}
    </Card>
  );
}

function readable(hex: string): string {
  const m = /^#([0-9a-f]{6})/i.exec(hex);
  if (!m) return "#000";
  const n = parseInt(m[1], 16);
  const y = 0.299 * ((n >> 16) & 255) + 0.587 * ((n >> 8) & 255) + 0.114 * (n & 255);
  return y > 150 ? "#000" : "#fff";
}

function luminanceWord(hex: string): string {
  return readable(hex) === "#fff" ? "dark" : "light";
}

// ---- fonts ----------------------------------------------------------------------------------------

export function FontsCard(p: {
  report: DesignReport; copy: Copy; preview: boolean; loaded: Set<string>; failed: Set<string>;
  onPreview: (on: boolean) => void; onOpen: (f: FontFamily) => void;
}) {
  const { fonts } = p.report;
  const hasFiles = fonts.families.some((f) => f.preview);
  // used by a role, declared by @font-face, loaded by the page, or linked (e.g. a Google Fonts stylesheet)
  const fams = fonts.families.filter((f) => f.roles.length || f.declared || f.loaded || f.site_weights.length > 0);
  return (
    <Card id="fonts" title="Fonts" hint={fonts.measured ? "as the page draws them" : "from the CSS; Deep scan checks what the page really draws"}
          extra={hasFiles && (
            <label className="check ds-preview-toggle" title="Load the site's own font files into this window to draw the samples">
              <input type="checkbox" checked={p.preview} onChange={(e) => p.onPreview(e.target.checked)} /> Preview with the site's fonts
            </label>
          )}>
      {fonts.summary.length > 0 && (
        <div className="ds-font-summary">
          {fonts.summary.map((l) => <div key={l}>{l}</div>)}
          <CopyBtn text={fonts.summary.join("\n")} what="the font summary" copy={p.copy} />
        </div>
      )}
      {fams.length === 0 && <p className="note">No fonts found yet.</p>}
      <div className="ds-fonts">
        {fams.map((f) => {
          const live = p.preview && f.preview && p.loaded.has(f.preview);
          const fallback = fallbackFor(f.category, fonts.roles.find((r) => r.font_id === f.id)?.stack);
          const weight = f.used_weights.length ? Math.max(...f.used_weights) : 400;
          return (
            <div key={f.id} className="ds-font">
              <div className="ds-font-head">
                <span className="ds-font-name">{f.family}</span>
                <CopyBtn text={f.family} what={`the name ${f.family}`} copy={p.copy} />
                <span className="spacer" />
                <span className={`chip src-${f.source}`}>{f.source_label}</span>
              </div>
              {f.site_name && <div className="note">The site calls it <code className="inline">{f.site_name}</code>; its font file says <b>{f.family}</b>.</div>}
              <div className="ds-sample" style={{ fontFamily: live ? `"${previewFamily(f.preview)}", ${fallback}` : fallback, fontWeight: weight }}>
                {f.icon_font ? "An icon font (its letters are pictures)" : SAMPLE}
              </div>
              <div className="muted ds-small">
                {live ? "Drawn with the site's font file." : p.preview && f.preview && p.failed.has(f.preview)
                  ? "The site's file couldn't be drawn here; this is a stand-in font."
                  : `A stand-in ${fallback} font, not the site's.`}
              </div>
              <dl className="ds-facts">
                {f.roles.length > 0 && <><dt>Used for</dt><dd>{rolesLabel(f.roles)}</dd></>}
                {f.used_weights.length > 0 && <><dt>Weights</dt><dd>{weightsLabel(f.used_weights)}{f.styles.includes("italic") ? ", italic" : ""}</dd></>}
                {f.variable && <><dt>Variable</dt><dd>{variableLabel(f)}</dd></>}
                {f.site_weights.length > 0 && f.site_weights.join() !== f.used_weights.join() && <><dt>The site loads</dt><dd>{weightsLabel(f.site_weights)}</dd></>}
                {f.category && <><dt>Category</dt><dd>{f.category}</dd></>}
                {f.source === "google" && f.google_missing.length > 0 && <><dt>Not on Google</dt><dd>{weightsLabel(f.google_missing)}</dd></>}
                {f.designer && <><dt>Designer</dt><dd>{f.designer}</dd></>}
                {f.foundry && <><dt>Foundry</dt><dd>{f.foundry}</dd></>}
                {f.license_url && <><dt>Licence</dt><dd className="ds-plain" title="From the font file: shown as text, not a link">{f.license_url}</dd></>}
                {f.version && <><dt>Version</dt><dd>{f.version}</dd></>}
              </dl>
              <div className="row-buttons">
                {f.link
                  ? <button className="primary small" onClick={() => p.onOpen(f)} title="Opens in your browser">Open on {f.link_label}</button>
                  : <span className="muted ds-small">{f.source === "system" ? "Comes with Windows/macOS: nothing to get." : f.source === "generic" ? "The computer's default font." : "No official free source found."}</span>}
              </div>
            </div>
          );
        })}
      </div>
      <p className="note">Fonts are often licensed. Use the official links to get them; MAGPIE doesn't save a site's font files.</p>
    </Card>
  );
}

// ---- type scale, contrast --------------------------------------------------------------------------

export function TypeScaleCard({ report, copy }: { report: DesignReport; copy: Copy }) {
  const ts = report.type_scale;
  const roles = report.fonts.roles;
  const max = Math.max(1, ...ts.steps.map((s) => s.px));
  if (!roles.length) return null;
  return (
    <Card id="type" title="Type scale" hint={ts.ratio ? `about ${ts.ratio}${ts.ratio_name ? `, ${ts.ratio_name}` : ""}` : undefined}>
      <div className="ds-roles">
        {roles.map((r) => (
          <div key={r.role} className="ds-role-row">
            <span className="ds-role-label">{r.label}</span>
            <span className="ds-role-bar"><span style={{ width: `${Math.max(4, (100 * (r.size_px ?? 0)) / max)}%` }} /></span>
            <span className="ds-role-size">{sizeLabel(r)}</span>
            <span className="muted ds-role-font" title={r.stack.join(", ")}>
              {r.family}, {r.weight_name} ({r.weight}){r.style === "italic" ? ", italic" : ""}
              {r.line_height != null && r.line_height !== "normal" ? ` · line ${r.line_height}` : ""}
              {r.letter_spacing && r.letter_spacing !== "normal" ? ` · tracking ${r.letter_spacing}` : ""}
              {r.transform && r.transform !== "none" ? ` · ${r.transform}` : ""}
            </span>
            {r.size_px != null && <CopyBtn text={`font: ${r.weight} ${r.size_px}px/${r.line_height ?? "normal"} ${r.stack.map((s) => (/\s/.test(s) ? `"${s}"` : s)).join(", ") || r.family};`}
                                           what={`the ${r.label} CSS`} copy={copy} label="CSS" />}
          </div>
        ))}
      </div>
    </Card>
  );
}

export function ContrastCard({ report }: { report: DesignReport }) {
  const rows = report.contrast;
  if (!rows.length) return null;
  const chip = (ok: boolean, label: string) => <span className={`chip ds-wcag ${ok ? "pass" : "fail"}`}>{ok ? "✓" : "✗"} {label}</span>;
  return (
    <Card id="contrast" title="Contrast" hint="WCAG 2.x: text against the background behind it">
      <div className="ds-contrast">
        {rows.map((r) => (
          <div key={r.role} className="ds-contrast-row">
            <span className="ds-aa" style={{ color: r.fg, background: r.bg }} aria-hidden="true">Aa</span>
            <span className="ds-contrast-label">{r.label}<span className="muted ds-small"> {r.fg.toUpperCase()} on {r.bg.toUpperCase()}</span></span>
            <b className="ds-ratio">{contrastLabel(r)}</b>
            {chip(r.large ? r.aa_large : r.aa, r.large ? "AA (large text)" : "AA")}
            {chip(r.aaa, "AAA")}
          </div>
        ))}
      </div>
      <p className="note">AA needs 4.5:1 for normal text and 3:1 for large text (24 px, or 18.7 px bold); AAA needs 7:1 and 4.5:1.</p>
    </Card>
  );
}

// ---- tokens, effects, layout -------------------------------------------------------------------------

const GROUPS: { id: keyof DesignReport["tokens"]; label: string }[] = [
  { id: "color", label: "Colours" }, { id: "size", label: "Sizes" }, { id: "font", label: "Fonts" }, { id: "other", label: "Other" },
];

export function TokensCard({ report, copy }: { report: DesignReport; copy: Copy }) {
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const total = GROUPS.reduce((n, g) => n + report.tokens[g.id].length, 0);
  if (!total) return null;
  const css = (list: Token[]) => `:root {\n${list.map((t) => `  ${t.name}: ${t.value};`).join("\n")}\n}`;
  return (
    <Card id="tokens" title="Design tokens" hint={`${total} CSS custom properties on :root`}
          extra={<CopyBtn text={css(GROUPS.flatMap((g) => report.tokens[g.id]))} what="every token as CSS" copy={copy} label="Copy as CSS" />}>
      {GROUPS.filter((g) => report.tokens[g.id].length).map((g) => {
        const list = report.tokens[g.id];
        const shown = open[g.id] ? list : list.slice(0, 12);
        return (
          <div key={g.id} className="ds-token-group">
            <div className="field-label">{g.label} <span className="muted">{list.length}</span></div>
            <div className="ds-tokens">
              {shown.map((t) => (
                <div key={t.name} className="ds-token">
                  {t.hex ? <span className="ds-dot checker"><span style={{ background: t.hex }} /></span> : <span className="ds-dot none" />}
                  <code className="ds-token-name" title={t.name}>{t.name}</code>
                  <span className="ds-token-value" title={t.raw ? `${t.value}\nwritten as ${t.raw}` : t.value}>{t.value}</span>
                  <CopyBtn text={`var(${t.name})`} what={`var(${t.name})`} copy={copy} label="var" />
                  <CopyBtn text={t.value} what={`the value of ${t.name}`} copy={copy} />
                </div>
              ))}
            </div>
            {list.length > 12 && <button className="link ds-more" onClick={() => setOpen({ ...open, [g.id]: !open[g.id] })}>
              {open[g.id] ? "Show fewer" : `Show all ${list.length}`}</button>}
          </div>
        );
      })}
    </Card>
  );
}

export function EffectsCard({ report, copy }: { report: DesignReport; copy: Copy }) {
  const e = report.effects;
  if (!e.shadows.length && !e.gradients.length && !e.radii.length) return null;
  const row = (kind: "shadow" | "gradient" | "radius", v: { css: string; count: number }) => {
    const safe = safePreviewCss(v.css);
    const style: React.CSSProperties = !safe ? {} : kind === "shadow" ? { boxShadow: safe }
      : kind === "gradient" ? { backgroundImage: safe } : { borderRadius: safe };
    const prop = kind === "shadow" ? "box-shadow" : kind === "gradient" ? "background" : "border-radius";
    return (
      <div key={kind + v.css} className="ds-effect">
        <span className={`ds-effect-preview ${kind}`} style={style} aria-hidden="true">{safe ? "" : "?"}</span>
        <code className="ds-effect-css" title={v.css}>{v.css}</code>
        <span className="muted ds-small">{v.count}×</span>
        <CopyBtn text={`${prop}: ${v.css};`} what={`this ${prop}`} copy={copy} />
      </div>
    );
  };
  return (
    <Card id="effects" title="Effects" hint={e.measured ? "the most used on the page" : "the most used in the CSS"}>
      {e.gradients.length > 0 && <><div className="field-label">Gradients</div><div className="ds-effects">{e.gradients.map((v) => row("gradient", v))}</div></>}
      {e.shadows.length > 0 && <><div className="field-label">Shadows</div><div className="ds-effects">{e.shadows.map((v) => row("shadow", v))}</div></>}
      {e.radii.length > 0 && <><div className="field-label">Corner radius</div><div className="ds-effects">{e.radii.map((v) => row("radius", v))}</div></>}
    </Card>
  );
}

export function LayoutCard({ report, copy }: { report: DesignReport; copy: Copy }) {
  const l = report.layout;
  if (!l.spacing.length && !l.max_width && !l.breakpoints.length) return null;
  const top = Math.max(1, ...l.spacing);
  return (
    <Card id="layout" title="Layout">
      {l.spacing.length > 0 && (
        <>
          <div className="field-label">Spacing scale <span className="muted">{l.measured ? "(margins, padding and gaps on the page)" : "(from the CSS)"}</span></div>
          <div className="ds-spacing">
            {l.spacing.map((s) => (
              <div key={s} className="ds-space" title={`${s} px`}>
                <span className="ds-space-bar" style={{ width: Math.max(2, Math.min(96, (96 * s) / top)) }} />
                <span>{s}</span>
              </div>
            ))}
            <CopyBtn text={spacingLine(l.spacing)} what="the spacing scale" copy={copy} />
          </div>
        </>
      )}
      {l.max_width != null && (
        <div className="ds-layout-line"><span className="field-label">Content width</span>
          <b>{typeof l.max_width === "number" ? `${l.max_width} px` : l.max_width}</b> <span className="muted">at most</span></div>
      )}
      {l.breakpoints.length > 0 && (
        <div className="ds-layout-line"><span className="field-label">Breakpoints</span>
          <span className="ds-bps">{l.breakpoints.map((b) => <span key={b.kind + b.px} className="chip" title={`@media (${b.kind}-width: ${b.px}px), ${b.count}×`}>{breakpointLabel(b)}</span>)}</span></div>
      )}
    </Card>
  );
}

// ---- brand, built with -------------------------------------------------------------------------------

const BRAND_IMAGES: { id: "logo" | "favicon" | "apple" | "og" | "hero"; label: string }[] = [
  { id: "logo", label: "Logo" }, { id: "favicon", label: "Favicon" }, { id: "apple", label: "App icon" },
  { id: "og", label: "Share image" }, { id: "hero", label: "Main picture" },
];

export function BrandCard({ report, copy, onImages }: { report: DesignReport; copy: Copy; onImages: () => void }) {
  const b = report.brand;
  return (
    <Card id="brand" title="Brand" extra={<button className="small" onClick={onImages} title="Open this page on the Website Ripper's Images side">Get all images</button>}>
      {(b.site_name || b.title) && (
        <div className="ds-brand-text">
          {b.site_name && <div className="ds-brand-name">{b.site_name}</div>}
          {b.title && b.title !== b.site_name && <div className="muted">{b.title}</div>}
          {b.description && <div className="ds-small">{b.description}</div>}
        </div>
      )}
      <div className="ds-brand-images">
        {BRAND_IMAGES.filter((i) => b.images[i.id]).map((i) => (
          <figure key={i.id} className={`ds-brand-img b-${i.id}`}>
            <div className="checker"><img src={`/design/img/${b.images[i.id]}`} alt={i.label} loading="lazy" draggable={false} /></div>
            <figcaption>{i.label}</figcaption>
          </figure>
        ))}
        {!BRAND_IMAGES.some((i) => b.images[i.id]) && <p className="note">No logo or icons found.</p>}
      </div>
      {(b.theme_colors.length > 0 || b.mask_color) && (
        <div className="ds-layout-line"><span className="field-label">Theme colour</span>
          {[...b.theme_colors, ...(b.mask_color ? [b.mask_color] : [])].map((h) => (
            <button key={h} className="ds-mini" style={{ background: h, color: readable(h) }} onClick={() => copy(h, h)} aria-label={`Copy ${h}`}>{h.toUpperCase()}</button>
          ))}
        </div>
      )}
    </Card>
  );
}

export function BuiltWithCard({ report }: { report: DesignReport }) {
  if (!report.built_with.length) return null;
  return (
    <Card id="built" title="Built with" hint="guesses from fingerprints in the page">
      <ul className="ds-built">
        {report.built_with.map((b) => (
          <li key={b.name}><b>{b.name}</b> <span className="chip">{b.kind}</span>
            <span className="muted ds-small ds-evidence" title={b.evidence}>{b.evidence}</span></li>
        ))}
      </ul>
    </Card>
  );
}

export const SECTIONS: { id: string; label: string }[] = [
  { id: "palette", label: "Palette" }, { id: "fonts", label: "Fonts" }, { id: "type", label: "Type scale" },
  { id: "contrast", label: "Contrast" }, { id: "tokens", label: "Tokens" }, { id: "effects", label: "Effects" },
  { id: "layout", label: "Layout" }, { id: "brand", label: "Brand" }, { id: "built", label: "Built with" },
];
