"""
"Watch clipboard" (setting watch_clipboard, off by default): when you
copy a link from YouTube, Twitch, TikTok, X or Instagram, the window offers to load it.

How, with no extra packages: a background thread asks Windows for the clipboard's
sequence number once a second (GetClipboardSequenceNumber: a counter, it reads
nothing). Only when the number changes AND the setting is on does it read the
clipboard text (Win32 API via ctypes). The text is used only if the whole of it is
one link to a supported site; anything else is dropped at once. Clipboard text is
never logged, stored or sent anywhere: a matching link goes to the window only.
"""
from __future__ import annotations

import ctypes
import logging
import sys
import threading
from typing import Any, Callable

from .engine.platforms import is_http_url, is_supported

log = logging.getLogger("magpie.clipboard")

MAX_CHARS = 4000
CF_UNICODETEXT = 13


def sequence_number() -> int:
    """Changes every time anything is copied (0 if unavailable)."""
    if sys.platform != "win32":  # pragma: no cover
        return 0
    return int(ctypes.windll.user32.GetClipboardSequenceNumber())


def read_text(max_chars: int = MAX_CHARS) -> str | None:
    """The clipboard's text, if it is text and not longer than max_chars."""
    if sys.platform != "win32":  # pragma: no cover
        return None
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalSize.restype = ctypes.c_size_t

    if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return None
    if not user32.OpenClipboard(None):
        return None                         # another program has it open; try next time
    try:
        h = user32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return None
        size = kernel32.GlobalSize(h)
        if size > (max_chars + 1) * 2:      # too long to be a link: don't even copy it
            return None
        ptr = kernel32.GlobalLock(h)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr, size // 2).split("\0", 1)[0]
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()


def supported_link(text: str | None) -> str | None:
    """The link, if the text is exactly one link to one of the five supported sites."""
    t = (text or "").strip()
    if not t or len(t) > MAX_CHARS or any(c.isspace() for c in t):
        return None
    if not is_http_url(t) or not is_supported(t):
        return None
    return t


class ClipboardWatcher:
    def __init__(self, settings: dict[str, Any], publish: Callable[[dict], None], interval: float = 1.0,
                 seq: Callable[[], int] = sequence_number, reader: Callable[[], str | None] = read_text):
        self.settings, self.publish, self.interval = settings, publish, interval
        self.seq, self.reader = seq, reader
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_seq: int | None = None
        self._last_url: str | None = None

    def start(self) -> None:
        if sys.platform != "win32" or self._thread:
            return
        self._thread = threading.Thread(target=self._loop, daemon=True, name="clipboard-watch")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def poll(self) -> str | None:
        """One look (the thread calls this every `interval` s). Returns a link it offered, if any."""
        if not self.settings.get("watch_clipboard"):
            self._last_seq = None             # turned off: next time, start from what's there now
            return None
        n = self.seq()
        if self._last_seq is None:            # just turned on: only links copied from now on count
            self._last_seq = n
            return None
        if n == self._last_seq:
            return None
        self._last_seq = n
        try:
            url = supported_link(self.reader())
        except OSError:
            return None
        if not url or url == self._last_url:
            return None
        self._last_url = url
        self.publish({"type": "clipboard", "url": url})
        return url

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.poll()
            except Exception:                   # never let the watcher die loudly
                log.debug("clipboard poll failed", exc_info=False)
