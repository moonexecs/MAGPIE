"""
Start MAGPIE:      pythonw -m magpie            (the desktop window; MAGPIE.bat does this)
                   python  -m magpie --no-window  (server only: prints a one-time start link,
                                                      for testing in a browser)

  1. Bind a random free port on 127.0.0.1 (never 0.0.0.0: other computers can't connect).
  2. Run uvicorn with the Starlette app in a background thread.
  3. Open a pywebview window (Microsoft Edge WebView2, part of Windows 11) at the
     one-time start link, which swaps itself for a session cookie (security.py).
  4. Remember the window's size, position and maximized state for next time.
  5. When the window closes: cancel running jobs, stop the server.

Only one MAGPIE window runs at a time (instance.py): starting it again brings
the open window to the front. The window and taskbar use assets/magpie.ico.
"""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import socket
import sys
import threading
import time

import uvicorn

from pathlib import Path

from . import config, desktop, diagnostics, instance, packaged, winsize
from .app import create_app
from .redact import redact
from .security import Guard

log = logging.getLogger("magpie")
ICON = Path(__file__).resolve().parent / "assets" / "magpie.ico"


class _RedactingFormatter(logging.Formatter):
    """Belt and braces: every log line goes through redact() (home path, cookies, URL queries)."""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def setup_logging(console: bool) -> None:
    config.ensure_dirs()
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fh = logging.handlers.RotatingFileHandler(config.LOG_DIR / "magpie.log", maxBytes=2 << 20,
                                              backupCount=3, encoding="utf-8")
    fh.setFormatter(_RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(fh)
    if console and sys.stderr:
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(_RedactingFormatter("%(levelname)s %(name)s: %(message)s"))
        root.addHandler(sh)


def bind_localhost(port: int = 0) -> socket.socket:
    """A listening-ready socket on 127.0.0.1 (port 0 = let Windows pick a free one)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        # Windows: no other program may bind the same port while we have it.
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    s.bind(("127.0.0.1", port))
    return s


def start_server(port: int = 0, worker_command: list[str] | None = None):
    """Start uvicorn in a thread. Returns (server, thread, guard, ctx)."""
    sock = bind_localhost(port)
    guard = Guard(sock.getsockname()[1])
    app, ctx = create_app(guard, worker_command=worker_command)
    server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False, lifespan="on",
                                           timeout_graceful_shutdown=3, server_header=False))
    t = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True, name="uvicorn")
    t.start()
    for _ in range(200):                     # wait up to 10 s for "started"
        if server.started or not t.is_alive():
            break
        time.sleep(0.05)
    if not server.started:
        raise RuntimeError("the local server didn't start (see data/logs/magpie.log)")
    log.info("MAGPIE server on 127.0.0.1:%s", guard.port)
    return server, t, guard, ctx


def _on_screen(x: int, y: int) -> bool:
    """Is (x, y) on a connected monitor? (A remembered position can be off-screen after unplugging one.)"""
    if sys.platform != "win32":
        return True
    import ctypes
    from ctypes import wintypes

    class POINT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

    user32 = ctypes.windll.user32
    user32.MonitorFromPoint.argtypes = [POINT, wintypes.DWORD]
    user32.MonitorFromPoint.restype = wintypes.HMONITOR
    return bool(user32.MonitorFromPoint(POINT(x + 40, y + 20), 0))   # 0 = MONITOR_DEFAULTTONULL


def run_window(guard: Guard, ctx) -> None:
    import webview

    win = dict(config.DEFAULT_SETTINGS["window"], **(ctx.settings.get("window") or {}))
    # 1280 x 720 by default; a remembered size/spot only if it fits on its monitor (winsize.py).
    sx, sy = win.get("x"), win.get("y")
    on = isinstance(sx, int) and isinstance(sy, int) and _on_screen(sx, sy)
    width, height, x, y = winsize.fit(win if on else {k: v for k, v in win.items() if k not in ("x", "y")},
                                      winsize.work_area(sx, sy) if on else winsize.work_area())
    maximized = bool(win.get("maximized"))
    window = webview.create_window("MAGPIE", guard.window_url, width=width, height=height, x=x, y=y,
                                   min_size=(winsize.MIN_W, winsize.MIN_H), background_color="#1b1d21", text_select=True,
                                   maximized=maximized)
    desktop.window = window
    geom = {"width": width, "height": height, "x": x, "y": y, "maximized": maximized}

    def on_resized(*args) -> None:
        # While maximized, keep the normal size/position for when it is restored.
        if not geom["maximized"] and len(args) >= 2 and all(isinstance(a, int) for a in args[-2:]):
            geom["width"], geom["height"] = args[-2], args[-1]

    def on_moved(*args) -> None:
        if not geom["maximized"] and len(args) >= 2 and all(isinstance(a, int) for a in args[-2:]):
            geom["x"], geom["y"] = args[-2], args[-1]

    def on_maximized(*_args) -> None:
        geom["maximized"] = True

    def on_restored(*_args) -> None:
        geom["maximized"] = False

    def on_closing(*_args) -> None:
        if geom["width"] >= 900 and geom["height"] >= 600:
            ctx.settings["window"] = dict(geom)
            ctx.save_settings()

    # Files dragged in from Explorer. A browser drop gives no paths; pywebview
    # 6.2.1 adds the full path (dataTransfer.files[i].pywebviewFullPath) to a 'drop'
    # handler registered from Python on the document. The page itself only handles
    # dragover (so the drop is allowed) and gets the files over SSE (ctx.drop_files).
    # pywebview forgets DOM handlers on every page load, so this runs on each 'loaded'.
    def on_drop(event) -> None:
        ctx.drop_files(desktop.dropped_paths(event))

    def bind_drop(*_args) -> None:
        from webview.dom import DOMEventHandler
        try:
            window.dom.document.on("drop", DOMEventHandler(on_drop, prevent_default=True))
        except Exception:
            log.exception("couldn't set up drag-and-drop")

    window.events.loaded += bind_drop
    window.events.resized += on_resized
    window.events.moved += on_moved
    window.events.closing += on_closing
    window.events.maximized += on_maximized
    window.events.restored += on_restored
    # private_mode: cookies/storage are not kept on disk between launches (the
    # session cookie is per launch anyway). No downloads through the webview.
    webview.settings["ALLOW_DOWNLOADS"] = False
    instance.set_app_id()
    webview.start(gui="edgechromium", private_mode=True, debug=False,
                  icon=str(ICON) if ICON.is_file() else None)


WEBVIEW2_PAGE = "https://developer.microsoft.com/microsoft-edge/webview2/"


def stop_for_webview2() -> bool:
    """Windows 11 has WebView2; an old Windows 10 may not. Say so instead of failing with a blank window."""
    if sys.platform != "win32" or diagnostics._webview2_version():
        return False
    import ctypes
    log.error("Microsoft Edge WebView2 isn't installed")
    if ctypes.windll.user32.MessageBoxW(
            None, "MAGPIE needs Microsoft Edge WebView2 to draw its window, and this PC doesn't have it.\n\n"
                  "It is free and comes from Microsoft. Open its download page now? Then start MAGPIE again.",
            "MAGPIE", 0x34) == 6:                              # Yes / No, warning icon; 6 = Yes
        desktop.open_url(WEBVIEW2_PAGE)
        return True
    return False                                               # try anyway


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="magpie")
    ap.add_argument("--no-window", action="store_true", help="server only; print a one-time start link")
    ap.add_argument("--port", type=int, default=0, help="fixed port (default: a random free one)")
    args = ap.parse_args(argv)
    if not args.no_window and not instance.acquire():
        # MAGPIE is already open: show that window instead of starting a second one.
        instance.bring_to_front()
        return 0
    # Data moved to %LOCALAPPDATA%\MAGPIE. The first start copies the old folder's
    # settings/history/archive over (after the single-instance check, so an old window that is
    # still open holds the mutex, so we never copy files it is writing).
    moved: list[str] = []
    move_error: Exception | None = None
    try:
        moved = config.migrate_legacy_data()
    except Exception as e:                  # noqa: BLE001 - never refuse to start over a copy
        move_error = e
    setup_logging(console=args.no_window)
    if moved:
        log.info("Copied %s from the old data folder into %s", ", ".join(moved), config.DATA_DIR)
    if move_error:
        log.warning("Could not copy the old data folder: %s", move_error)
    if not args.no_window and stop_for_webview2():
        return 1
    if packaged.FROZEN:
        packaged.tidy_updates()
    server, thread, guard, ctx = start_server(args.port)
    try:
        if args.no_window:
            # Printed to the console only (never logged): anyone with it can open the app once.
            print(f"MAGPIE is running. Open this link once (it only works one time):\n  {guard.window_url}",
                  flush=True)
            while thread.is_alive():
                thread.join(0.5)
        else:
            run_window(guard, ctx)
    except KeyboardInterrupt:
        pass
    finally:
        ctx.jobs.shutdown()
        server.should_exit = True
        thread.join(5)
        if not args.no_window:
            instance.pid_file().unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
