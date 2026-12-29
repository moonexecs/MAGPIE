"""
Only one MAGPIE window at a time.

Starting MAGPIE while it already runs brings the open window to the front
instead of opening a second one (two windows would share one data folder and
fight over the same settings file). The installed MAGPIE and the one in the project folder
use the same data folder, so they count as one app.

How: a named Windows mutex ("Local\\MAGPIE-<hash of the data folder>"), held for as
long as the app runs; Windows frees it when the process ends, even after a crash.
The running instance writes its process id to data/instance.pid, so the second
start can find that process's window (by its owner, not just by the window title
"MAGPIE").
"""
from __future__ import annotations

import ctypes
import hashlib
import os
import sys
from pathlib import Path

from . import config

ERROR_ALREADY_EXISTS = 183
SW_RESTORE = 9
_held: list[int] = []                 # keep the handle alive for the life of the process


def mutex_name(root: Path | None = None) -> str:
    digest = hashlib.sha256(str((root or config.DATA_DIR)).lower().encode("utf-8")).hexdigest()[:16]
    return f"Local\\MAGPIE-{digest}"


def pid_file() -> Path:
    return config.DATA_DIR / "instance.pid"


def acquire(name: str | None = None) -> bool:
    """True if we are the only MAGPIE (and now hold the mutex); False if another one runs."""
    if sys.platform != "win32":  # pragma: no cover
        return True
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    h = kernel32.CreateMutexW(None, False, name or mutex_name())
    err = ctypes.get_last_error()
    if not h:
        return True                    # can't tell: don't block the start
    if err == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(h)
        return False
    _held.append(h)
    try:
        config.ensure_dirs()
        pid_file().write_text(str(os.getpid()), encoding="ascii")
    except OSError:
        pass
    return True


def bring_to_front(title: str = "MAGPIE") -> bool:
    """Show the other instance's window (restored, in front). True if it was found."""
    if sys.platform != "win32":  # pragma: no cover
        return False
    try:
        other = int(pid_file().read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return False
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    found: list[int] = []
    proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(hwnd, _lparam):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == other and user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, buf, 256)
            if buf.value == title:
                found.append(hwnd)
                return False
        return True

    user32.EnumWindows(proc_type(each), 0)
    if not found:
        return False
    hwnd = found[0]
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    user32.SetForegroundWindow(hwnd)
    return True


def set_app_id(app_id: str = "MAGPIE.App") -> None:
    """Group the window under its own taskbar button with its own icon (not as 'Python')."""
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(ctypes.c_wchar_p(app_id))
        except (AttributeError, OSError):
            pass
