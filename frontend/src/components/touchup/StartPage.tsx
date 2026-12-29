// Touch Up before a picture is open: Browse…, drop, paste or type a path.

import { BigPicture } from "./BigPicture";
import type { TouchUpEditor } from "./useTouchUp";

export function StartPage({ ed }: { ed: TouchUpEditor }) {
  const { state, busy, banner, typedPath } = ed;
  return (
    <main className="workspace tu-start-wrap">
      <section className="stage">
        <div className="empty-stage tu-start">
          <h1>Touch Up</h1>
          <p>Remove a background, recolour a logo, rotate and trim: the small fixes that used to mean opening Photoshop.
            Everything happens on this computer.</p>
          <div className="row-buttons tu-start-buttons">
            <button className="primary big" disabled={!!busy || !state.desktop} onClick={() => void ed.browse("open")}
                    title={state.desktop ? "Choose a picture" : "Browse… works in the MAGPIE window"}>Browse…</button>
            <span className="muted">or drop a picture here, or press <kbd>Ctrl</kbd>+<kbd>V</kbd> to paste one</span>
          </div>
          <form className="folder-row tu-pathbox" onSubmit={(e) => { e.preventDefault(); void ed.openPath(); }}>
            <input type="text" value={typedPath} placeholder="…or type a picture's path, like D:\Logos\logo.jpg" spellCheck={false}
                   aria-label="Picture path" onChange={(e) => ed.setPath(e.target.value)} />
            <button type="submit" disabled={!typedPath.trim() || !!busy}>Open</button>
          </form>
          {busy && <p className="note">{busy}…</p>}
          {banner && <div className={`banner ${banner.kind} inline`} role={banner.kind === "error" ? "alert" : "status"}>
            <div className="banner-text">{banner.text}</div></div>}
          <BigPicture ed={ed} />
          <ul className="tu-what">
            <li><b>Remove background</b>: one click for solid backgrounds, clean edges, holes in letters too.</li>
            <li><b>Colour</b>: make a logo white or black, replace a colour, hue, brightness, contrast.</li>
            <li><b>Draw</b>: paint with any colour, erase, and bring erased parts back.</li>
            <li><b>Layers</b>: put a logo or another picture on top, then move, resize and turn it.</li>
            <li><b>Shape</b>: crop, resize, rotate, flip, trim the empty edges.</li>
            <li><b>Save &amp; Export</b> as PNG (transparent), WebP or JPG, next to the original.</li>
          </ul>
          <p className="note">No AI and no uploads: photos with busy backgrounds are cut out by hand with the Pen or the Magnetic lasso.</p>
        </div>
      </section>
    </main>
  );
}
