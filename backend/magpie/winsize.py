"""
Where and how big the MAGPIE window opens.

Default: 1280 x 720, centred on the screen. A remembered size/position is reused only
if it fits inside the work area (screen minus taskbar) of the monitor it was on, so the
window never opens spilling onto a second monitor. A remembered size as big as the whole
screen (what Windows reports for a maximized window, e.g. 1936 x 1048 at -8,-8) is not a
real "normal" size: it falls back to the default, centred.
"""
from __future__ import annotations

import sys

DEFAULT_W, DEFAULT_H = 1280, 720
MIN_W, MIN_H = 900, 600
MARGIN = 40          # a remembered size must leave at least this much of the work area free


def work_area(x: int | None = None, y: int | None = None) -> tuple[int, int, int, int] | None:
    """(left, top, right, bottom) of the work area of the monitor nearest (x, y); primary if no point."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class POINT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    user32 = ctypes.windll.user32
    user32.MonitorFromPoint.argtypes = [POINT, wintypes.DWORD]
    user32.MonitorFromPoint.restype = wintypes.HMONITOR
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
    user32.GetMonitorInfoW.restype = wintypes.BOOL
    # The window's centre-ish point decides its monitor; (0, 0) is always on the primary one.
    px, py = (x + 200, y + 100) if isinstance(x, int) and isinstance(y, int) else (0, 0)
    mon = user32.MonitorFromPoint(POINT(px, py), 2)           # 2 = MONITOR_DEFAULTTONEAREST
    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(MONITORINFO)
    if not mon or not user32.GetMonitorInfoW(mon, ctypes.byref(info)):
        return None
    r = info.rcWork
    return r.left, r.top, r.right, r.bottom


def fit(saved: dict | None, area: tuple[int, int, int, int] | None) -> tuple[int, int, int | None, int | None]:
    """(width, height, x, y) for the window; x/y None = let pywebview centre it (no screen info)."""
    saved = saved or {}
    w, h = saved.get("width"), saved.get("height")
    x, y = saved.get("x"), saved.get("y")
    if area is None:
        w = min(max(int(w or DEFAULT_W), MIN_W), DEFAULT_W * 2)
        h = min(max(int(h or DEFAULT_H), MIN_H), DEFAULT_H * 2)
        return w, h, None, None

    left, top, right, bottom = area
    aw, ah = right - left, bottom - top
    usable = (isinstance(w, int) and isinstance(h, int) and MIN_W <= w <= aw - MARGIN and MIN_H <= h <= ah - MARGIN)
    if not usable:
        w, h, x, y = DEFAULT_W, DEFAULT_H, None, None
    w, h = min(w, aw), min(h, ah)                               # a tiny screen: never bigger than it
    if isinstance(x, int) and isinstance(y, int) and left <= x and top <= y and x + w <= right and y + h <= bottom:
        return w, h, x, y                                       # remembered spot, fully on this monitor
    return w, h, left + (aw - w) // 2, top + (ah - h) // 2      # centred on this monitor
