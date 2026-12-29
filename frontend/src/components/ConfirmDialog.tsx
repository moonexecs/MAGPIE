// MAGPIE's own "are you sure?" pop-up, in place of window.confirm, whose title in
// the desktop window is the local server's address ("127.0.0.1:65372 says").
//
//   const ok = await askConfirm("Discard your edits to this picture?", { ok: "Discard", cancel: "Keep editing" });
//
// <ConfirmHost /> is mounted once (App.tsx). Enter = the OK button, Esc or a click outside = cancel;
// while it is open no other shortcut sees the keys (window capture listener).

import { useEffect, useRef, useState, type ReactNode } from "react";

export interface ConfirmOptions {
  title?: string;        // default "MAGPIE"
  ok?: string;           // default "OK"
  cancel?: string;       // default "Cancel"
  other?: string;        // a third button between the two (askChoice)
  danger?: boolean;      // the OK button in red (it deletes something)
}

type Answer = "ok" | "other" | "cancel";

interface Ask extends ConfirmOptions {
  message: ReactNode;
  notice?: boolean;      // only an OK button, and a click outside doesn't close it (showNotice)
  resolve: (a: Answer) => void;
}

let show: ((a: Ask) => void) | null = null;

/** Ask a yes/no question in MAGPIE's own dialog. Falls back to window.confirm if no host is mounted. */
export async function askConfirm(message: string, opts: ConfirmOptions = {}): Promise<boolean> {
  return (await askChoice(message, opts)) === "ok";
}

/** The same with a third answer: `opts.other` names its button. */
export function askChoice(message: string, opts: ConfirmOptions = {}): Promise<Answer> {
  if (!show) return Promise.resolve(window.confirm(message) ? "ok" : "cancel");
  const open = show;
  return new Promise((resolve) => open({ ...opts, message, resolve }));
}

/** Something to read: an OK button, and a second one if `opts.other` names it. Esc just closes it ("cancel"). */
export function showNotice(title: string, message: ReactNode, opts: ConfirmOptions = {}): Promise<Answer> {
  const open = show;
  return new Promise((resolve) => (open ? open({ ...opts, title, message, notice: true, resolve }) : resolve("cancel")));
}

export function ConfirmHost() {
  const [ask, setAsk] = useState<Ask | null>(null);
  const okBtn = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    show = (a) => setAsk((cur) => {
      cur?.resolve("cancel");          // a second question replaces the first, which counts as "no"
      return a;
    });
    return () => { show = null; };
  }, []);

  function answer(a: Answer) {
    if (!ask) return;
    ask.resolve(a);
    setAsk(null);
  }

  useEffect(() => {
    if (!ask) return;
    const before = document.activeElement as HTMLElement | null;
    okBtn.current?.focus();
    function onKey(e: KeyboardEvent) {
      e.stopPropagation();
      if (e.key === "Escape") {
        e.preventDefault();
        answer("cancel");
      } else if (e.key === "Enter") {
        // Enter on another focused button means that button.
        e.preventDefault();
        const on = e.target as HTMLElement;
        if (on.closest?.("#confirm-msg button")) return on.click();      // a link in the text
        answer(on.closest?.(".confirm-cancel") ? "cancel" : on.closest?.(".confirm-other") ? "other" : "ok");
      } else if (e.key === "Tab") {
        // Keep focus on the buttons.
        const btns = Array.from(document.querySelectorAll<HTMLButtonElement>(".confirm-box button"));
        const i = btns.indexOf(document.activeElement as HTMLButtonElement);
        e.preventDefault();
        btns[(i + (e.shiftKey ? btns.length - 1 : 1)) % btns.length]?.focus();
      } else if (!(e.key === " " && (e.target as HTMLElement).closest?.(".confirm-box"))) {
        e.preventDefault();
      }
    }
    window.addEventListener("keydown", onKey, true);
    return () => {
      window.removeEventListener("keydown", onKey, true);
      before?.focus?.();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ask]);

  if (!ask) return null;
  return (
    <div className="confirm-backdrop" onMouseDown={(e) => e.target === e.currentTarget && !ask.notice && answer("cancel")}>
      <div className="confirm-box" role="alertdialog" aria-modal="true" aria-labelledby="confirm-title" aria-describedby="confirm-msg">
        <h2 id="confirm-title">{ask.title ?? "MAGPIE"}</h2>
        <div id="confirm-msg">{typeof ask.message === "string" ? <p>{ask.message}</p> : ask.message}</div>
        <div className="confirm-actions">
          {!ask.notice && <button className="confirm-cancel" onClick={() => answer("cancel")}>{ask.cancel ?? "Cancel"}</button>}
          {ask.other && <button className="confirm-other" onClick={() => answer("other")}>{ask.other}</button>}
          <button ref={okBtn} className={ask.danger ? "danger" : "primary"} onClick={() => answer("ok")}>{ask.ok ?? "OK"}</button>
        </div>
      </div>
    </div>
  );
}
