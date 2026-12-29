"""
Touch Up: the quick image editor's server side.

All pixel work happens in the window (<canvas> + a Web Worker). The server only:
  * decodes pictures the window can't show (HEIC, TIFF, ...) into a PNG through FFmpeg
    (`decode_args`), and
  * saves the finished picture the window uploads as a PNG: PNG is copied as it is,
    WebP / JPG are converted by FFmpeg (`plan_save`). Every save is one job in the shared
    Jobs panel (tool "touchup"), never overwriting.

The window never names a path: "next to the original" is the registered file's own folder,
a pasted picture goes to <download folder>\\Images\\Edited, and "a folder" is checked like
every other destination (app._abs_folder).
"""
from __future__ import annotations

import re
import secrets
from pathlib import Path
from typing import Any

from . import config
from .engine import convert
from .engine.paths import sanitize_component
from .local import png_size

FORMATS = ("png", "webp", "jpg")
EXTS = {"png": "png", "webp": "webp", "jpg": "jpg"}
LABELS = {"png": "PNG", "webp": "WebP", "jpg": "JPG"}
MAX_SAVE_BYTES = 200 * 1024 * 1024          # the PNG the window uploads
# What the window's <img> can show by itself; anything else is decoded by /api/touchup/decode.
WINDOW_FORMATS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".avif", ".ico", ".svg"}
PASTED_STEM = "pasted image"


class SaveError(ValueError):
    """A save the server refuses (bad options, not a PNG)."""


def needs_decode(name: str) -> bool:
    return Path(name).suffix.lower() not in WINDOW_FORMATS


def decode_args(src: Path, out: Path) -> list[str]:
    """FFmpeg arguments: the first picture of `src` as an RGBA PNG (HEIC grids are joined by FFmpeg)."""
    return ["-i", str(src), "-map", "0:v:0", "-frames:v", "1", "-pix_fmt", "rgba", "-map_metadata", "-1",
            "-f", "image2", "-c:v", "png", str(out)]


def clean_options(raw: dict[str, Any]) -> dict[str, Any]:
    """The save options from the query string, checked."""
    fmt = str(raw.get("format") or "png").lower()
    if fmt not in FORMATS:
        raise SaveError("Unknown format.")
    try:
        quality = int(raw.get("quality") or 90)
    except (TypeError, ValueError):
        raise SaveError("Bad quality.") from None
    if not 1 <= quality <= 100:
        raise SaveError("Bad quality.")
    lossless = str(raw.get("lossless") or "0") in ("1", "true")
    bg = str(raw.get("background") or "#ffffff")
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", bg):
        raise SaveError("Bad background colour.")
    return {"format": fmt, "quality": quality, "lossless": lossless, "background": bg.lower()}


def output_name(source_name: str | None, fmt: str) -> str:
    """'logo.jpg' -> 'logo (edited).png'; a pasted picture -> 'pasted image (edited).png'."""
    stem = Path(source_name).stem if source_name else PASTED_STEM
    ext = EXTS[fmt]
    return sanitize_component(f"{stem or PASTED_STEM} (edited).{ext}", fallback=f"edited.{ext}")


def pasted_folder(settings: dict[str, Any]) -> Path:
    base = settings.get("download_dir") or str(config.default_download_dir())
    return Path(base) / "Images" / "Edited"


def store_upload(data: bytes) -> tuple[Path, int, int]:
    """Check the uploaded PNG and keep it in a job-* temp folder (removed by the worker after
    the save, or by jobs.clean_stale_temp after a crash). Returns (path, width, height)."""
    if len(data) > MAX_SAVE_BYTES:
        raise SaveError("That picture is too big to save.")
    try:
        w, h = png_size(data)
    except ValueError as e:                             # LocalPathError is a ValueError
        raise SaveError(str(e)) from None
    folder = config.TMP_DIR / f"job-touchup-{secrets.token_hex(8)}"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "upload.png"
    path.write_bytes(data)
    return path, w, h


def plan_save(upload: Path, width: int, height: int, opts: dict[str, Any]) -> dict[str, Any]:
    """The worker's job fields for one save: PNG = copy (the window's drawing IS the result),
    WebP / JPG = FFmpeg with no resize (the window already sized it)."""
    fmt = opts["format"]
    if fmt == "png":
        return {"mode": "copy", "args": [], "input_args": [], "ext": "png", "estimate": upload.stat().st_size}
    info = {"kind": "image", "alpha": True, "animated": False, "frames": 1,
            "video": {"width": width, "height": height, "codec": "png", "pix_fmt": "rgba", "input": "0:0"}}
    o: dict[str, Any] = {"resize": {"mode": "none"}, "full_chroma": True, "quality": opts["quality"],
                         "keep_alpha": fmt != "jpg", "background": opts["background"]}
    if fmt == "webp" and opts["lossless"]:
        o["quality"] = 100                               # the Converter's WebP at 100 is lossless
    p = convert.plan(info, fmt, o)
    if not p.ok:
        raise SaveError(p.error or "Can't save in that format.")
    return {"mode": p.mode or "convert", "args": p.args, "input_args": p.input_args, "ext": p.ext,
            "estimate": p.estimate or upload.stat().st_size, "warnings": list(p.warnings or [])}


__all__ = ["FORMATS", "LABELS", "MAX_SAVE_BYTES", "SaveError", "needs_decode", "decode_args", "clean_options",
           "output_name", "pasted_folder", "store_upload", "plan_save", "png_size"]
