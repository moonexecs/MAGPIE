"""
Small Windows desktop actions for finished downloads, with no extra packages:

  open_file()       open with the default app (os.startfile)
  open_url()        a fixed https link from the About page, in the default browser
  show_in_folder()  Explorer with the file selected
  copy_text()       put text on the clipboard (Win32 API via ctypes)
  copy_file()       put a file on the clipboard (CF_HDROP), so Ctrl+V in Discord attaches it
  copy_image()      put a picture on the clipboard ("PNG" + CF_DIBV5, transparency kept) (Touch Up)
  pick_folder()     the native folder dialog, through the pywebview window
  pick_file()       the native "Open" dialog (the cookies.txt choice: only its path is used)
  save_file()       the native "Save as" dialog (failed lists, debug logs)

The server only calls these with paths of files MAGPIE itself produced (a
job's result), never with a path sent by the page.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path
from typing import Any

# The pywebview window, set by __main__ when running as the desktop app.
# None when the server runs on its own (development / browser testing).
window: Any = None


def open_file(path: str | Path) -> None:
    os.startfile(str(path))  # noqa: S606 - our own output file, opened with its default app


def open_url(url: str) -> None:
    """Open an https link in the default browser (About page: only links from about.py)."""
    if not url.startswith("https://"):
        raise ValueError("only https links")
    os.startfile(url)  # noqa: S606 - a fixed link from about.NOTICES, checked by the caller


def show_in_folder(path: str | Path) -> None:
    p = str(Path(path).resolve())
    if '"' in p:                      # can't happen on Windows (illegal in names); refuse anyway
        raise ValueError("bad path")
    # explorer.exe needs exactly  /select,"<path>"  as its command line.
    subprocess.Popen(f'explorer.exe /select,"{p}"')


def copy_text(text: str) -> None:
    """Copy Unicode text to the Windows clipboard (CF_UNICODETEXT)."""
    if sys.platform != "win32":  # pragma: no cover
        raise OSError("clipboard is Windows-only here")
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    CF_UNICODETEXT, GMEM_MOVEABLE = 13, 0x0002

    data = (text + "\0").encode("utf-16-le")
    if not user32.OpenClipboard(None):
        raise OSError("clipboard is busy")
    try:
        user32.EmptyClipboard()
        h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h:
            raise OSError("out of memory")
        ptr = kernel32.GlobalLock(h)
        ctypes.memmove(ptr, data, len(data))
        kernel32.GlobalUnlock(h)
        if not user32.SetClipboardData(CF_UNICODETEXT, h):
            kernel32.GlobalFree(h)
            raise OSError("couldn't set the clipboard")
        # On success the clipboard owns the memory: don't free it.
    finally:
        user32.CloseClipboard()


def dropfiles_bytes(paths: list[str]) -> bytes:
    """
    The CF_HDROP clipboard data for files: a DROPFILES header (20 bytes:
    pFiles = 20, pt = (0, 0), fNC = 0, fWide = 1) followed by the full paths as
    UTF-16, each ending in NUL, plus one more NUL at the end.
    """
    import struct
    header = struct.pack("<IiiII", 20, 0, 0, 0, 1)
    body = "".join(p + "\0" for p in paths) + "\0"
    return header + body.encode("utf-16-le")


def copy_file(path: str | Path) -> None:
    """
    Put a FILE on the clipboard (as Explorer's Copy does): Ctrl+V in Discord,
    Explorer or a chat app pastes/attaches the file itself. CF_HDROP via ctypes,
    plus "Preferred DropEffect" = copy so Explorer copies rather than moves.
    Only ever called with a file MAGPIE itself made.
    """
    if sys.platform != "win32":  # pragma: no cover
        raise OSError("clipboard is Windows-only here")
    p = str(Path(path).resolve())
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterClipboardFormatW.restype = wintypes.UINT
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    CF_HDROP, GMEM_MOVEABLE, DROPEFFECT_COPY = 15, 0x0002, 1

    def put(fmt: int, data: bytes) -> None:
        h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h:
            raise OSError("out of memory")
        ptr = kernel32.GlobalLock(h)
        ctypes.memmove(ptr, data, len(data))
        kernel32.GlobalUnlock(h)
        if not user32.SetClipboardData(fmt, h):
            kernel32.GlobalFree(h)
            raise OSError("couldn't set the clipboard")

    effect = user32.RegisterClipboardFormatW("Preferred DropEffect")
    if not user32.OpenClipboard(None):
        raise OSError("clipboard is busy")
    try:
        user32.EmptyClipboard()
        put(CF_HDROP, dropfiles_bytes([p]))
        if effect:
            put(effect, DROPEFFECT_COPY.to_bytes(4, "little"))
    finally:
        user32.CloseClipboard()


def png_bytes(rgba: bytes, w: int, h: int, level: int = 1) -> bytes:
    """A plain RGBA PNG (no filters) from raw pixels, with only zlib: no image library needed."""
    import struct
    import zlib
    stride = w * 4
    raw = b"".join(b"\0" + rgba[y * stride:(y + 1) * stride] for y in range(h))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, level)) + chunk(b"IEND", b""))


def dibv5_bytes(rgba: bytes, w: int, h: int) -> bytes:
    """CF_DIBV5 data: a BITMAPV5HEADER (32-bit BGRA, alpha mask, sRGB) then the rows bottom-up."""
    import struct
    header = struct.pack("<IiiHHIIiiII4I I36sIIII III", 124, w, h, 1, 32, 3, w * h * 4, 2835, 2835, 0, 0,
                         0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000, 0x73524742, b"\0" * 36, 0, 0, 0, 4, 0, 0, 0)
    bgra = bytearray(rgba)
    bgra[0::4], bgra[2::4] = rgba[2::4], rgba[0::4]
    stride = w * 4
    rows = b"".join(bytes(bgra[y * stride:(y + 1) * stride]) for y in range(h - 1, -1, -1))
    return header + rows


def copy_image(rgba: bytes, w: int, h: int) -> None:
    """
    Put a picture on the clipboard: the registered "PNG" format (browsers, Discord, Office,
    GIMP read it, with transparency) and CF_DIBV5 (Paint and older apps; Windows makes CF_DIB
    from it). `rgba` is w*h*4 bytes of straight (not premultiplied) RGBA.
    """
    if sys.platform != "win32":  # pragma: no cover
        raise OSError("clipboard is Windows-only here")
    if len(rgba) != w * h * 4:
        raise ValueError("pixel data doesn't match the size")
    png, dib = png_bytes(rgba, w, h), dibv5_bytes(rgba, w, h)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterClipboardFormatW.restype = wintypes.UINT
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    CF_DIBV5, GMEM_MOVEABLE = 17, 0x0002

    def put(fmt: int, data: bytes) -> None:
        hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not hmem:
            raise OSError("out of memory")
        ptr = kernel32.GlobalLock(hmem)
        ctypes.memmove(ptr, data, len(data))
        kernel32.GlobalUnlock(hmem)
        if not user32.SetClipboardData(fmt, hmem):
            kernel32.GlobalFree(hmem)
            raise OSError("couldn't set the clipboard")

    png_fmt = user32.RegisterClipboardFormatW("PNG")
    if not user32.OpenClipboard(None):
        raise OSError("clipboard is busy")
    try:
        user32.EmptyClipboard()
        if png_fmt:
            put(png_fmt, png)
        put(CF_DIBV5, dib)
    finally:
        user32.CloseClipboard()


def clipboard_png() -> bytes | None:
    """The clipboard's "PNG" data, for tests."""
    if sys.platform != "win32":  # pragma: no cover
        return None
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterClipboardFormatW.restype = wintypes.UINT
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalSize.restype = ctypes.c_size_t
    fmt = user32.RegisterClipboardFormatW("PNG")
    if not user32.OpenClipboard(None):
        return None
    try:
        hmem = user32.GetClipboardData(fmt)
        if not hmem:
            return None
        ptr = kernel32.GlobalLock(hmem)
        try:
            return ctypes.string_at(ptr, kernel32.GlobalSize(hmem))
        finally:
            kernel32.GlobalUnlock(hmem)
    finally:
        user32.CloseClipboard()


def clipboard_files() -> list[str]:
    """The files on the clipboard (CF_HDROP), for tests and diagnostics."""
    if sys.platform != "win32":  # pragma: no cover
        return []
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    shell32.DragQueryFileW.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
    shell32.DragQueryFileW.restype = wintypes.UINT
    if not user32.OpenClipboard(None):
        raise OSError("clipboard is busy")
    try:
        h = user32.GetClipboardData(15)
        if not h:
            return []
        n = shell32.DragQueryFileW(h, 0xFFFFFFFF, None, 0)
        out = []
        for i in range(n):
            size = shell32.DragQueryFileW(h, i, None, 0) + 1
            buf = ctypes.create_unicode_buffer(size)
            shell32.DragQueryFileW(h, i, buf, size)
            out.append(buf.value)
        return out
    finally:
        user32.CloseClipboard()


def pick_folder(start: str | None = None) -> str | None:
    """The native folder dialog. Returns the chosen folder, or None if cancelled."""
    if window is None:
        raise RuntimeError("no window")
    import webview

    initial = start if start and Path(start).is_dir() else ""
    result = window.create_file_dialog(webview.FileDialog.FOLDER, directory=initial)
    if not result:
        return None
    return str(result[0] if isinstance(result, (list, tuple)) else result)


def save_file(start: str | None, filename: str) -> str | None:
    """The native "Save as" dialog (text files). Returns the chosen path, or None if cancelled."""
    if window is None:
        raise RuntimeError("no window")
    import webview

    initial = start if start and Path(start).is_dir() else ""
    result = window.create_file_dialog(webview.FileDialog.SAVE, directory=initial, save_filename=filename,
                                       file_types=("Text files (*.txt)",))
    if not result:
        return None
    return str(result[0] if isinstance(result, (list, tuple)) else result)


def pick_file(start: str | None, file_types: tuple[str, ...]) -> str | None:
    """The native "Open file" dialog. Returns the chosen path (the file is not opened)."""
    if window is None:
        raise RuntimeError("no window")
    import webview

    initial = start if start and Path(start).is_dir() else ""
    result = window.create_file_dialog(webview.FileDialog.OPEN, directory=initial, allow_multiple=False,
                                       file_types=file_types)
    if not result:
        return None
    return str(result[0] if isinstance(result, (list, tuple)) else result)


MEDIA_FILE_TYPES = (
    "Media files (*.png;*.jpg;*.jpeg;*.jfif;*.webp;*.gif;*.bmp;*.tif;*.tiff;*.avif;*.heic;*.heif;*.svg;"
    "*.mp4;*.m4v;*.mov;*.mkv;*.webm;*.avi;*.wmv;*.flv;*.ts;*.m2ts;*.mts;*.mpg;*.mpeg;*.3gp;"
    "*.mp3;*.wav;*.flac;*.m4a;*.aac;*.ogg;*.opus;*.wma;*.aif;*.aiff)",
    "All files (*.*)",
)


def pick_files(start: str | None, file_types: tuple[str, ...] = MEDIA_FILE_TYPES) -> list[str]:
    """The native "Open" dialog with multi-select (the Converter's Browse…). Returns the chosen paths."""
    if window is None:
        raise RuntimeError("no window")
    import webview

    initial = start if start and Path(start).is_dir() else ""
    result = window.create_file_dialog(webview.FileDialog.OPEN, directory=initial, allow_multiple=True,
                                       file_types=file_types)
    if not result:
        return []
    return [str(r) for r in (result if isinstance(result, (list, tuple)) else [result])]


def dropped_paths(event: dict[str, Any]) -> list[str]:
    """
    Full paths from a pywebview DOM 'drop' event (pywebview 6.2.1: the window
    attaches the Explorer path as dataTransfer.files[i].pywebviewFullPath).
    """
    files = ((event or {}).get("dataTransfer") or {}).get("files") or []
    out = []
    for f in files if isinstance(files, list) else []:
        p = f.get("pywebviewFullPath") if isinstance(f, dict) else None
        if isinstance(p, str) and p:
            out.append(p)
    return out
