"""
Where output files go, and what they are called.

  render_filename()   filename template -> safe Windows file name
  render_subfolder()  subfolder template ("{platform}/{uploader}") -> safe relative path
  sanitize_component() one path component made safe for Windows
  output_path()       dest folder + subfolder + file name, checked against the allowed root
  ensure_within()     refuses any path that escapes its root (no path traversal)
  move_into_place()   moves the finished file in, auto-numbering instead of overwriting
  check_free_space()  compares free space with an estimated size
  job_temp_dir()      a fresh data/tmp/<job> folder, removed afterwards

MAGPIE does its own sanitizing instead of yt-dlp's "windowsfilenames",
which swaps illegal characters for full-width look-alikes ("：", "⧸").
"""
from __future__ import annotations

import contextlib
import os
import re
import shutil
import unicodedata
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from .. import config

DEFAULT_FILENAME_TEMPLATE = "{title}.{ext}"

# Windows refuses these as file names, with or without an extension ("CON.txt").
# Windows 11 also treats the superscript-digit forms (COM¹ …) as reserved.
_RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
_RESERVED |= {f"{p}{d}" for p in ("COM", "LPT") for d in "123456789¹²³"}

# Characters Windows doesn't allow in names, and what we put instead.
_REPLACE = {
    ":": " -", "/": "-", "\\": "-", "|": "-",
    "<": "(", ">": ")", '"': "'", "?": "", "*": "",
}

MAX_COMPONENT = 200   # characters (UTF-16 units) per file/folder name; Windows' hard limit is 255
MAX_PATH = 259        # classic Windows MAX_PATH minus the terminator; we keep under it


def _utf16_len(s: str) -> int:
    """Windows counts name lengths in UTF-16 code units (an emoji counts as 2)."""
    return len(s.encode("utf-16-le")) // 2


def _truncate_utf16(s: str, limit: int) -> str:
    """Cut s to at most `limit` UTF-16 units without splitting a character."""
    if limit <= 0:
        return ""
    out, used = [], 0
    for ch in s:
        n = 2 if ord(ch) > 0xFFFF else 1
        if used + n > limit:
            break
        out.append(ch)
        used += n
    return "".join(out)


def sanitize_component(name: str, fallback: str = "untitled", max_len: int = MAX_COMPONENT) -> str:
    """
    Make one file/folder name safe for Windows:
      - illegal characters  < > : " / \\ | ? *  and control characters replaced
      - runs of whitespace collapsed; no leading dots/spaces, no trailing dots/spaces
      - reserved device names (CON, NUL, COM1 …) get a leading underscore
      - at most `max_len` UTF-16 units (keeping the extension, if any)
      - "." / ".." / empty become `fallback`
    """
    name = unicodedata.normalize("NFC", str(name or ""))
    out = []
    for ch in name:
        if ch in _REPLACE:
            out.append(_REPLACE[ch])
        elif ord(ch) < 32 or ch == "\x7f" or unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp"):
            # control and invisible format characters (incl. bidi overrides) -> space / dropped
            out.append(" " if ch in "\t\r\n" else "")
        else:
            out.append(ch)
    name = re.sub(r"\s+", " ", "".join(out)).strip()
    # "https://..." would become "https - - ..."; collapse runs of dashes.
    name = re.sub(r"(?:\s*-\s*){2,}", " - ", name)
    # No trailing dots/spaces/dashes (Windows drops trailing dots and spaces
    # silently) and no leading dots (".." tricks, hidden-looking names).
    name = re.sub(r"[\s.-]+$", "", name).lstrip(". ")
    if not name:
        name = fallback
    # Keep within the length limit; trim the stem, not the extension.
    if _utf16_len(name) > max_len:
        stem, dot, ext = name.rpartition(".")
        if dot and 0 < len(ext) <= 5 and stem:
            name = _truncate_utf16(stem, max_len - len(ext) - 1).rstrip(". ") + "." + ext
        else:
            name = _truncate_utf16(name, max_len).rstrip(". ")
    # Reserved device names are checked on the part before the first dot.
    if name.split(".")[0].rstrip(" ").upper() in _RESERVED:
        name = "_" + name
    return name or fallback


def filename_timecode(seconds: float | None) -> str:
    """
    Timecode that is legal in a file name (no ':'):
      5 -> 0m05s, 90.5 -> 1m30.5s, 3723 -> 1h02m03s
    """
    if seconds is None:
        return ""
    ms_total = int(round(max(0.0, seconds) * 1000))
    h, rem = divmod(ms_total, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    sec = f"{s:02d}"
    if ms:
        sec += f".{ms:03d}".rstrip("0")
    if h:
        return f"{h}h{m:02d}m{sec}s"
    return f"{m}m{sec}s"


class _SafeDict(dict):
    """str.format_map helper: unknown fields render as empty instead of raising."""

    def __missing__(self, key: str) -> str:
        return ""


def template_fields(info: dict[str, Any], *, platform: str, start: float | None, end: float | None,
                    ext: str, preset: str = "", quality: str = "") -> dict[str, str]:
    """The values a template may use. All are strings; missing ones are ''."""
    date = str(info.get("upload_date") or info.get("release_date") or "")
    if re.fullmatch(r"\d{8}", date):
        date = f"{date[:4]}-{date[4:6]}-{date[6:]}"
    idx = info.get("playlist_index")
    section = start is not None or end is not None   # full video => {in}/{out} are empty
    return {
        "title": str(info.get("title") or info.get("id") or "untitled"),
        "uploader": str(info.get("uploader") or info.get("channel") or info.get("uploader_id") or ""),
        "platform": platform,
        "id": str(info.get("id") or ""),
        "date": date,
        "playlist_title": str(info.get("playlist_title") or info.get("playlist") or ""),
        "playlist_index": f"{int(idx):02d}" if isinstance(idx, int) else "",
        "in": filename_timecode(start or 0) if section else "",
        "out": filename_timecode(end) if end is not None else ("end" if section else ""),
        "ext": ext.lstrip("."),
        "preset": preset,
        "quality": quality,
    }


def _render(template: str, fields: dict[str, str]) -> str:
    try:
        return template.format_map(_SafeDict(fields))
    except (ValueError, IndexError, KeyError, AttributeError):
        # A broken template (stray "{") falls back to the default.
        return DEFAULT_FILENAME_TEMPLATE.format_map(_SafeDict(fields))


def _tidy(name: str) -> str:
    """Remove the empty brackets a full-video download leaves: '[-]', '()', '[]'."""
    name = re.sub(r"\[\s*-?\s*\]|\(\s*\)", "", name)
    name = re.sub(r"\s+", " ", name)
    return re.sub(r"\s+\.", ".", name).strip()


def render_filename(template: str | None, fields: dict[str, str], max_len: int = MAX_COMPONENT) -> str:
    """
    Filename template -> one safe file name that ends in .{ext}.

    Field values are sanitized before they are inserted, so a title like
    "a/b\\..\\c" can never add folders. If the name is too long, the title is
    shortened first so the brackets and the extension survive.
    """
    template = template or DEFAULT_FILENAME_TEMPLATE
    ext = fields.get("ext", "")
    if "{ext}" not in template:
        template += ".{ext}"
    clean = {k: sanitize_component(v, fallback="", max_len=max_len) if v else "" for k, v in fields.items()}
    clean["ext"] = ext
    name = _tidy(_render(template, clean))
    over = _utf16_len(name) - max_len
    if over > 0 and clean.get("title"):
        clean["title"] = _truncate_utf16(clean["title"], max(8, _utf16_len(clean["title"]) - over)).rstrip(". ")
        name = _tidy(_render(template, clean))
    name = sanitize_component(name, fallback=f"untitled.{ext}" if ext else "untitled", max_len=max_len)
    if ext and not name.lower().endswith("." + ext.lower()):
        name = f"{name}.{ext}"
    return name


def render_subfolder(template: str | None, fields: dict[str, str]) -> Path:
    """
    Subfolder template ("{platform}/{uploader}") -> a RELATIVE path whose parts
    are each sanitized. Empty parts (e.g. no playlist) are dropped, and "." /
    ".." can't survive sanitizing, so the result never climbs out of its root.
    """
    if not template:
        return Path()
    parts = []
    for raw in re.split(r"[\\/]+", template):
        if not raw.strip():
            continue
        clean = {k: sanitize_component(v, fallback="") if v else "" for k, v in fields.items()}
        value = _tidy(_render(raw, clean))
        if value:
            parts.append(sanitize_component(value, fallback=""))
    return Path(*[p for p in parts if p and p not in (".", "..")])


_MEDIA_EXT = re.compile(r"\.(mp4|m4v|mov|mkv|webm|avi|gif|mp3|wav|m4a|flac|ogg|opus|aac|png|jpe?g|webp|avif|bmp|tiff?)$", re.I)


def typed_name(raw: str | None) -> str | None:
    """
    The name typed in a tool's save bar, without its extension (MAGPIE adds the right one), or
    None if nothing was typed. "a/b" can't add folders: the characters are made safe.
    """
    text = _MEDIA_EXT.sub("", str(raw or "").strip()).strip()
    return sanitize_component(text, fallback="") or None if text else None


def literal_template(name: str) -> str:
    """A typed name as a file name template: its braces mean braces."""
    return name.replace("{", "{{").replace("}", "}}") + ".{ext}"


class PathError(ValueError):
    """An output path that MAGPIE refuses to write to."""


def ensure_within(path: str | Path, root: str | Path) -> Path:
    """
    Resolve `path` and require that it is `root` or inside it. Raises PathError
    otherwise. Symlinks and "..", "C:\\other", "\\\\server\\share" are resolved first.
    """
    root_r = Path(root).resolve()
    p = Path(path)
    if not p.is_absolute():
        p = root_r / p
    p_r = p.resolve()
    try:
        p_r.relative_to(root_r)
    except ValueError:
        raise PathError(f"refusing to write outside the chosen folder: {p_r}") from None
    return p_r


def allowed_roots(settings: dict[str, Any], chosen: str | Path | None = None) -> list[Path]:
    """Folders MAGPIE may write into: the chosen folder, the configured ones, and data/tmp."""
    roots: list[str | Path] = [config.TMP_DIR]
    if chosen:
        roots.append(chosen)
    if settings.get("download_dir"):
        roots.append(settings["download_dir"])
    roots += settings.get("recent_dirs") or []
    roots += list((settings.get("platform_dirs") or {}).values())
    out: list[Path] = []
    for r in roots:
        try:
            rp = Path(r).resolve()
        except (OSError, ValueError):
            continue
        if rp.is_absolute() and rp not in out:
            out.append(rp)
    return out


@dataclass
class OutputTarget:
    folder: Path      # final folder (dest + subfolder), inside root
    name: str         # wanted file name (auto-numbered at move time if taken)
    root: Path        # the dest folder the user chose

    @property
    def path(self) -> Path:
        return self.folder / self.name


def output_path(dest: str | Path, fields: dict[str, str], filename_template: str | None = None,
                subfolder_template: str | None = None) -> OutputTarget:
    """Build the target folder + name for a download, checked to stay inside dest."""
    dest_p = Path(dest)
    if not dest_p.is_absolute():
        raise PathError(f"the output folder must be an absolute path: {dest}")
    root = dest_p.resolve()
    folder = ensure_within(root / render_subfolder(subfolder_template, fields), root)
    # Keep the whole path under MAX_PATH where possible by shortening the name.
    room = MAX_PATH - _utf16_len(str(folder)) - 1 - len(" (99)")
    name = render_filename(filename_template, fields, max_len=max(40, min(MAX_COMPONENT, room)))
    ensure_within(folder / name, root)
    return OutputTarget(folder=folder, name=name, root=root)


def numbered(name: str, n: int) -> str:
    """'clip.mov', 2 -> 'clip (2).mov'"""
    stem, dot, ext = name.rpartition(".")
    if not dot:
        return f"{name} ({n})"
    return f"{stem} ({n}).{ext}"


def next_free_name(folder: Path, name: str) -> Path:
    """First of name, 'name (2)', 'name (3)' … that doesn't exist yet."""
    candidate = folder / name
    n = 2
    while candidate.exists():
        candidate = folder / numbered(name, n)
        n += 1
    return candidate


def move_into_place(src: Path, target: OutputTarget) -> Path:
    """
    Move the finished file from data/tmp into the output folder. Never
    overwrites: if the name is taken, it becomes 'name (2).ext' and so on.

    os.rename on Windows fails if the target exists, so the final step is an
    atomic "rename only if free". Moving to another drive copies to a hidden
    temporary name in the target folder first, then renames it.
    """
    target.folder.mkdir(parents=True, exist_ok=True)
    ensure_within(target.folder, target.root)
    staged = src
    try:
        for _ in range(1000):
            final = ensure_within(next_free_name(target.folder, target.name), target.root)
            try:
                os.rename(staged, final)
                return final
            except FileExistsError:
                continue                          # somebody took the name: try the next number
            except OSError as e:
                if getattr(e, "winerror", None) == 17 or e.errno == 18:   # other drive
                    tmp = target.folder / f".magpie-{uuid.uuid4().hex[:8]}.part"
                    shutil.copyfile(staged, tmp)
                    if staged is not src:
                        staged.unlink(missing_ok=True)
                    staged = tmp
                    continue
                raise
        raise PathError("could not find a free file name")
    finally:
        if staged is not src and staged.exists():
            staged.unlink(missing_ok=True)


def free_bytes(path: str | Path) -> int:
    """Free space on the drive holding `path` (or its nearest existing parent)."""
    p = Path(path).resolve()
    while not p.exists() and p.parent != p:
        p = p.parent
    return shutil.disk_usage(p).free


def check_free_space(folder: str | Path, needed: int, margin: int = 200 * 1024 * 1024) -> tuple[bool, int]:
    """(enough?, free bytes). Keeps `margin` (200 MB) spare so Windows never runs dry."""
    free = free_bytes(folder)
    return free >= needed + margin, free


@contextlib.contextmanager
def job_temp_dir(prefix: str = "job") -> Iterator[Path]:
    """A new data/tmp/<prefix>-<id> folder that is deleted afterwards, even on errors/cancel."""
    config.ensure_dirs()
    d = config.TMP_DIR / f"{prefix}-{uuid.uuid4().hex[:12]}"
    d.mkdir(parents=True)
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)
