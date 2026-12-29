// Touch Up tab: small image fixes that used to mean opening Photoshop.
// A Photoshop-style layout, split into components/touchup/*:
//
//   MenuBar      Image / Adjust / Effects menus, undo / redo, before / after, Close, Save & Export
//   OptionsRow   the current tool's quick options and one line of help
//   ToolStrip    icon-only tools on the left (three lassos share a slot)
//   Viewport     the picture, zoom / pan, drawing with the mouse
//   Properties   the panels on the right: Colour, Layers, and between them only what the tool or menu item needs
//   Layers       the layers, from the second one on with a row each
//   ColorPicker  MAGPIE's own colour square + hue strip
//   StatusBar    zoom, picture size, what shows behind transparency
//   SaveDialog   format, size, folder, copy
//   useTouchUp   the document, undo and every operation (nothing leaves the computer)
//
// What is where (tools, menus, keys, panel contents) is data in touchupTools.ts.
//
// Keys (outside text boxes): the tool letters in touchupTools.ts, Ctrl+Z / Ctrl+Y undo/redo,
// Ctrl+S Save & Export, 0 fit, 1 100 %, + / - zoom, hold Space to pan, hold \ for the original,
// Enter closes a path or applies the crop, Backspace / Delete undo a path, Ctrl+V pastes a picture,
// Ctrl+O opens another picture, arrow keys nudge the layer with the Move tool (Shift: 10 pixels),
// [ and ] change the brush size, X swaps the two colours, Alt+click with the Brush takes a colour.

import { forwardRef, useEffect, useImperativeHandle } from "react";
import { BigPicture } from "../components/touchup/BigPicture";
import { MenuBar } from "../components/touchup/MenuBar";
import { OptionsRow } from "../components/touchup/OptionsRow";
import { Properties } from "../components/touchup/Properties";
import { SaveDialog } from "../components/touchup/SaveDialog";
import { StartPage } from "../components/touchup/StartPage";
import { StatusBar } from "../components/touchup/StatusBar";
import { ToolStrip } from "../components/touchup/ToolStrip";
import { useTouchUp, type TouchUpProps } from "../components/touchup/useTouchUp";
import { Viewport } from "../components/touchup/Viewport";
import { nextZoom } from "../touchupLogic";
import { keepsKey, showsColour, STROKES, toolForKey } from "../touchupTools";
import type { LocalFile } from "../types";
import { useKeydown } from "../useKeydown";

export interface TouchUpHandle {
  goBack: () => boolean;
  addFiles: (files: LocalFile[], problems: string[]) => void;
  dropStarted: (count: number) => void;
  noDropPaths: () => void;
  openFile: (file: LocalFile) => void;
  openImage: (blob: Blob, name: string) => void;      // The Image Ripper's Edit button
}

export const TouchUpTab = forwardRef<TouchUpHandle, TouchUpProps>(function TouchUpTab(p, ref) {
  const ed = useTouchUp(p);
  const { active, state, pic, source, banner, setBanner, path, cropRect, setSpace, setShowOrig, setAltPick } = ed;

  useImperativeHandle(ref, () => ({
    goBack: ed.goBack,
    addFiles: ed.addFiles,
    dropStarted: () => ed.setBusy("Opening"),
    noDropPaths: () => setBanner({ kind: "info", text: "Dropping works in the MAGPIE window. Here, use Browse…, a path or Ctrl+V." }),
    openFile: (f) => void ed.openFile(f),
    openImage: (blob, name) => void ed.openImage(blob, name),
  }));

  // Ctrl+V: a copied picture (from a browser, Snipping Tool, …) opens, or becomes a layer of the open one.
  useEffect(() => {
    if (!active) return;
    function onPaste(e: ClipboardEvent) {
      const el = e.target as HTMLElement | null;
      if (el?.closest?.("input, textarea, [contenteditable]")) return;
      const item = Array.from(e.clipboardData?.items ?? []).find((i) => i.kind === "file" && i.type.startsWith("image/"));
      const blob = item?.getAsFile();
      if (blob) {
        e.preventDefault();
        void ed.paste(blob);
      }
    }
    window.addEventListener("paste", onPaste);
    return () => window.removeEventListener("paste", onPaste);
  });

  useKeydown((e: KeyboardEvent) => {
    if (!active) return;
    const k = e.key.toLowerCase(), ctrl = e.ctrlKey || e.metaKey;
    if (ctrl && k === "s" && !e.shiftKey && !e.altKey) {
      e.preventDefault();                      // never the browser's "save page"
      if (pic.current) ed.setSaveOpen(true);
      return;
    }
    if (ed.saveOpen) return;                   // the dialog is on top: no tool keys behind it
    const el = e.target as HTMLElement;
    if (el.closest?.("[contenteditable]") || keepsKey(el.tagName ?? "", (el as HTMLInputElement).type ?? "", e.key)) return;
    if (ctrl && k === "o" && !e.shiftKey && !e.altKey) {
      e.preventDefault();
      if (state.desktop && !ed.busy && !ed.stroke.current && !ed.moving.current) void ed.browse("open");
      return;
    }
    if (ctrl && (k === "z" || k === "y")) {
      e.preventDefault();
      if (ed.busy) return;
      if (k === "y" || e.shiftKey) ed.redo();
      else ed.undo();
      return;
    }
    if (ed.stroke.current || (ed.moving.current && e.key !== "Escape")) {      // in the middle of a drag no key changes the tool or the picture
      e.preventDefault();
      return;
    }
    if (e.key === "Alt" && ed.tool === "brush" && pic.current) {
      e.preventDefault();                      // not the window's menu
      ed.setAltPick(true);
      return;
    }
    if (ctrl || e.altKey || !pic.current) return;
    const arrow = ed.tool === "move" && !ed.panel ? { arrowleft: [-1, 0], arrowright: [1, 0], arrowup: [0, -1], arrowdown: [0, 1] }[k] : undefined;
    if (arrow) ed.nudge(arrow[0] * (e.shiftKey ? 10 : 1), arrow[1] * (e.shiftKey ? 10 : 1));
    else if (e.key === " ") setSpace(true);
    else if (e.key === "\\") setShowOrig(true);
    else if (e.key === "Enter" && cropRect) ed.applyCrop();
    else if (e.key === "Enter" && path.length >= 3) ed.finishPath(path);
    else if (e.key === "Backspace" && path.length) ed.setPathPts(path.slice(0, -1));
    else if (e.key === "Delete" && path.length) ed.setPathPts([]);
    else if (k === "0") ed.fit();
    else if (k === "1") ed.zoomTo(1);
    else if (k === "+" || k === "=") ed.zoomTo(nextZoom(ed.zoom, 1));
    else if (k === "-") ed.zoomTo(nextZoom(ed.zoom, -1));
    else if ((k === "[" || k === "]") && STROKES[ed.tool]) ed.stepBrush(k === "]" ? 1 : -1);
    else if (k === "x" && showsColour(ed.tool, ed.panel, ed.picking)) ed.swapColours();
    else {
      const t = toolForKey(k, ed.tool);
      if (!t) return;
      ed.selectTool(t);
    }
    e.preventDefault();
  });
  useEffect(() => {
    function up(e: KeyboardEvent) {
      if (e.key === " ") setSpace(false);
      if (e.key === "\\") setShowOrig(false);
      if (e.key === "Alt") setAltPick(false);
    }
    const away = () => setAltPick(false);      // Alt+Tab: its key-up goes to the other window
    window.addEventListener("keyup", up);
    window.addEventListener("blur", away);
    return () => { window.removeEventListener("keyup", up); window.removeEventListener("blur", away); };
  }, [setSpace, setShowOrig, setAltPick]);

  /** A mouse click on a button must not leave the focus on it (Space would press it again instead of
   *  panning); it does end typing in a text box. Tab still reaches every button. */
  function keepFocus(e: React.MouseEvent) {
    const el = e.target as HTMLElement;
    if (!el.closest("button, .tu-layer") || el.closest("input")) return;
    e.preventDefault();
    (document.activeElement as HTMLElement | null)?.blur?.();
  }

  return (
    <div className="tab-pane" hidden={!active}>
      {!source ? <StartPage ed={ed} /> : (
        <main className="workspace tu-editor" onMouseDown={keepFocus}>
          <MenuBar ed={ed} />
          <OptionsRow ed={ed} />
          <ToolStrip ed={ed} />
          <section className="tu-stage">
            {banner && (
              <div className={`banner ${banner.kind} inline`} role={banner.kind === "error" ? "alert" : "status"}>
                <div className="banner-text">{banner.text}</div>
                {banner.action && <button onClick={() => { setBanner(null); banner.action!.run(); }}>{banner.action.label}</button>}
                <button className="icon" aria-label="Dismiss" onClick={() => setBanner(null)}>✕</button>
              </div>
            )}
            <BigPicture ed={ed} />
            <Viewport ed={ed} />
          </section>
          <Properties ed={ed} />
          <StatusBar ed={ed} />
          {ed.saveOpen && active && <SaveDialog ed={ed} />}
        </main>
      )}
    </div>
  );
});
