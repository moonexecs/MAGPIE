"""
What an image file really is, and how big it is in pixels, from its first bytes.

The Image Ripper never trusts a site's Content-Type: the type is decided here
from the file's magic bytes, and anything that isn't a picture is dropped.
Dimensions come from the headers (stdlib only, no decoding):
  PNG (IHDR), JPEG (SOFn), GIF (screen size), WebP (VP8 / VP8L / VP8X),
  AVIF/HEIC (the `ispe` box), BMP, ICO (the largest entry), TIFF (IFD0),
  SVG (width/height, else viewBox).
"""
from __future__ import annotations

import re
import struct

# type id -> (label shown in the grid, file extension, content type served to the window)
TYPES: dict[str, tuple[str, str, str]] = {
    "png": ("PNG", "png", "image/png"),
    "jpg": ("JPG", "jpg", "image/jpeg"),
    "gif": ("GIF", "gif", "image/gif"),
    "webp": ("WebP", "webp", "image/webp"),
    "avif": ("AVIF", "avif", "image/avif"),
    "heic": ("HEIC", "heic", "image/heic"),
    "bmp": ("BMP", "bmp", "image/bmp"),
    "ico": ("ICO", "ico", "image/x-icon"),
    "tiff": ("TIFF", "tiff", "image/tiff"),
    "svg": ("SVG", "svg", "image/svg+xml"),
}

_SVG_HEAD = re.compile(rb"^\s*(?:<\?xml[^>]*\?>\s*|<!--.*?-->\s*|<!DOCTYPE[^>]*>\s*)*<svg[\s>]", re.I | re.S)


def sniff(data: bytes) -> str | None:
    """The type id of a picture (see TYPES), or None if it isn't one we know."""
    head = data[:64]
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head[4:8] == b"ftyp":
        brands = {head[8:12]} | {head[i:i + 4] for i in range(16, min(len(head), 32), 4)}
        if brands & {b"avif", b"avis"}:
            return "avif"
        if brands & {b"heic", b"heix", b"heim", b"heis", b"mif1", b"msf1"}:
            return "heic"
        return None
    if head[:2] == b"BM" and len(data) > 26:
        return "bmp"
    if head[:4] == b"\x00\x00\x01\x00" and len(data) > 6 and struct.unpack_from("<H", data, 4)[0] > 0:
        return "ico"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    text = data[:4096].lstrip(b"\xef\xbb\xbf")
    if _SVG_HEAD.match(text):
        return "svg"
    return None


def dimensions(kind: str | None, data: bytes) -> tuple[int, int] | None:
    """(width, height) in pixels, or None when the header doesn't say."""
    try:
        fn = _DIMS.get(kind or "")
        return fn(data) if fn else None
    except (struct.error, IndexError, ValueError):
        return None


def _png(d: bytes) -> tuple[int, int] | None:
    if d[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", d[16:24])


def _jpeg(d: bytes) -> tuple[int, int] | None:
    i = 2
    n = len(d)
    while i + 9 < n:
        if d[i] != 0xFF:
            i += 1
            continue
        marker = d[i + 1]
        if marker == 0xFF:                    # fill byte
            i += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        seg = struct.unpack(">H", d[i + 2:i + 4])[0]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h, w = struct.unpack(">HH", d[i + 5:i + 9])
            return (w, h) if w and h else None
        if marker == 0xDA:                    # start of scan before any SOF: give up
            return None
        i += 2 + seg
    return None


def _gif(d: bytes) -> tuple[int, int]:
    return struct.unpack("<HH", d[6:10])


def _webp(d: bytes) -> tuple[int, int] | None:
    chunk = d[12:16]
    if chunk == b"VP8 ":
        # frame tag (3 bytes) + start code 9d 01 2a + 14-bit width/height
        if d[23:26] != b"\x9d\x01\x2a":
            return None
        w, h = struct.unpack("<HH", d[26:30])
        return w & 0x3FFF, h & 0x3FFF
    if chunk == b"VP8L":
        if d[20] != 0x2F:
            return None
        b = int.from_bytes(d[21:25], "little")
        return (b & 0x3FFF) + 1, ((b >> 14) & 0x3FFF) + 1
    if chunk == b"VP8X":
        w = int.from_bytes(d[24:27], "little") + 1
        h = int.from_bytes(d[27:30], "little") + 1
        return w, h
    return None


def _isobmff(d: bytes) -> tuple[int, int] | None:
    """AVIF / HEIC: the largest `ispe` (image spatial extent) box anywhere in the meta box."""
    best = None
    for m in re.finditer(rb"ispe", d[:1 << 20]):
        p = m.start() + 4 + 4                 # box type, then version/flags
        if p + 8 <= len(d):
            w, h = struct.unpack(">II", d[p:p + 8])
            if w and h and (best is None or w * h > best[0] * best[1]):
                best = (w, h)
    return best


def _bmp(d: bytes) -> tuple[int, int] | None:
    header = struct.unpack_from("<I", d, 14)[0]
    if header == 12:
        w, h = struct.unpack_from("<HH", d, 18)
    else:
        w, h = struct.unpack_from("<ii", d, 18)
    return abs(w), abs(h)


def _ico(d: bytes) -> tuple[int, int] | None:
    count = struct.unpack_from("<H", d, 4)[0]
    best = None
    for k in range(min(count, 64)):
        e = 6 + 16 * k
        if e + 16 > len(d):
            break
        w, h = d[e] or 256, d[e + 1] or 256
        if best is None or w * h > best[0] * best[1]:
            best = (w, h)
    return best


def _tiff(d: bytes) -> tuple[int, int] | None:
    end = "<" if d[:2] == b"II" else ">"
    off = struct.unpack_from(end + "I", d, 4)[0]
    n = struct.unpack_from(end + "H", d, off)[0]
    w = h = None
    for k in range(min(n, 200)):
        e = off + 2 + 12 * k
        tag, typ = struct.unpack_from(end + "HH", d, e)
        val = struct.unpack_from(end + ("H" if typ == 3 else "I"), d, e + 8)[0]
        if tag == 256:
            w = val
        elif tag == 257:
            h = val
    return (w, h) if w and h else None


_LEN = re.compile(r"^\s*([0-9]*\.?[0-9]+)\s*(px)?\s*$")


def svg_dimensions(text: str) -> tuple[int, int] | None:
    """width/height in px from the root <svg>; else from viewBox; None if neither (or % sizes)."""
    m = re.search(r"<svg\b([^>]*)>", text[:65536], re.I | re.S)
    if not m:
        return None
    attrs = dict((k.lower(), v) for k, v in re.findall(r'([\w:-]+)\s*=\s*["\']([^"\']*)["\']', m.group(1)))
    w, h = _LEN.match(attrs.get("width", "")), _LEN.match(attrs.get("height", ""))
    vb = re.split(r"[\s,]+", attrs.get("viewbox", "").strip())
    vbw = vbh = None
    if len(vb) == 4:
        try:
            vbw, vbh = float(vb[2]), float(vb[3])
        except ValueError:
            pass
    if w and h:
        return max(1, round(float(w.group(1)))), max(1, round(float(h.group(1))))
    if vbw and vbh and vbw > 0 and vbh > 0:
        if w:                                  # one side given: keep the viewBox's shape
            ww = float(w.group(1))
            return max(1, round(ww)), max(1, round(ww * vbh / vbw))
        if h:
            hh = float(h.group(1))
            return max(1, round(hh * vbw / vbh)), max(1, round(hh))
        return max(1, round(vbw)), max(1, round(vbh))
    return None


def _svg(d: bytes) -> tuple[int, int] | None:
    return svg_dimensions(d[:65536].decode("utf-8", errors="replace"))


_DIMS = {"png": _png, "jpg": _jpeg, "gif": _gif, "webp": _webp, "avif": _isobmff, "heic": _isobmff,
         "bmp": _bmp, "ico": _ico, "tiff": _tiff, "svg": _svg}


def animated(kind: str | None, data: bytes) -> bool:
    """A cheap check for animation (GIF with 2+ frames, animated WebP, APNG)."""
    if kind == "gif":
        return data.count(b"\x21\xf9\x04") > 1
    if kind == "webp":
        return data[12:16] == b"VP8X" and bool(data[20] & 0x02)
    if kind == "png":
        return b"acTL" in data[:4096]
    return False
