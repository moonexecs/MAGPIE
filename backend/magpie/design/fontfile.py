"""
Read what a font file says about itself (Design Ripper): the `name` table
(family, subfamily, full name, version, foundry, designer, licence...), `OS/2`
(weight class, italic, vendor id) and `fvar` (the weight range of a variable font).

Sites often rename their fonts (Squarespace and Wix serve "font_0", "wf_..."), but the
file still records its real names. Formats, recognised by their magic bytes:

  TTF / OTF (sfnt)   plain struct reads; a TrueType collection (ttcf) uses its first font
  WOFF               the same tables, each one zlib-compressed (or stored)
  WOFF2              one Brotli stream holding every table. Only glyf/loca/hmtx are ever
                     "transformed" in WOFF2; name, OS/2 and fvar never are, so decompressing
                     the stream up to the last table we need and slicing it is enough.

Untrusted input: every offset and length is checked, the file is capped (MAX_FILE) and
decompression stops at MAX_DECOMPRESSED. Text from the file (names, URLs) is data only:
the UI shows it as text and never turns it into a link.
"""
from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field
from typing import Any

MAX_FILE = 5 * 1024 * 1024
MAX_DECOMPRESSED = 32 * 1024 * 1024
MAX_NAME_LEN = 2000
WANTED = (b"name", b"OS/2", b"fvar")

NAME_IDS = {0: "copyright", 1: "family", 2: "subfamily", 4: "full_name", 5: "version", 6: "postscript_name",
            8: "manufacturer", 9: "designer", 11: "vendor_url", 12: "designer_url", 13: "license",
            14: "license_url", 16: "typographic_family", 17: "typographic_subfamily"}

# WOFF2's known-table index (the spec's table of 63 tags).
WOFF2_TAGS = [t.encode("latin-1").ljust(4) for t in (
    "cmap head hhea hmtx maxp name OS/2 post cvt fpgm glyf loca prep CFF VORG EBDT EBLC gasp hdmx kern LTSH PCLT "
    "VDMX vhea vmtx BASE GDEF GPOS GSUB EBSC JSTF MATH CBDT CBLC COLR CPAL SVG sbix acnt avar bdat bloc bsln cvar "
    "fdsc feat fmtx fvar gvar hsty just lcar mort morx opbd prop trak Zapf Silf Glat Gloc Feat Sill").split()]


class FontError(ValueError):
    """Not a font file we can read (the message is plain words)."""


@dataclass
class FontInfo:
    format: str                                       # ttf | otf | woff | woff2 | ttc
    names: dict[str, str] = field(default_factory=dict)
    weight_class: int | None = None
    italic: bool = False
    vendor: str = ""
    weight_range: tuple[int, int] | None = None       # a variable font's wght axis

    @property
    def family(self) -> str:
        return self.names.get("typographic_family") or self.names.get("family") or ""

    @property
    def style(self) -> str:
        return self.names.get("typographic_subfamily") or self.names.get("subfamily") or ""

    def public(self) -> dict[str, Any]:
        return {"format": self.format, "family": self.family, "style": self.style,
                "full_name": self.names.get("full_name", ""), "version": self.names.get("version", ""),
                "foundry": self.names.get("manufacturer", ""), "designer": self.names.get("designer", ""),
                "copyright": self.names.get("copyright", ""), "license": self.names.get("license", "")[:400],
                "license_url": self.names.get("license_url", ""), "vendor_url": self.names.get("vendor_url", ""),
                "weight_class": self.weight_class, "italic": self.italic, "vendor": self.vendor,
                "weight_range": list(self.weight_range) if self.weight_range else None}


def sniff(data: bytes) -> str | None:
    """ttf | otf | woff | woff2 | ttc, from the first four bytes."""
    head = data[:4]
    if head == b"wOFF":
        return "woff"
    if head == b"wOF2":
        return "woff2"
    if head == b"OTTO":
        return "otf"
    if head in (b"\x00\x01\x00\x00", b"true", b"typ1"):
        return "ttf"
    if head == b"ttcf":
        return "ttc"
    return None


def read(data: bytes) -> FontInfo:
    """FontInfo for a font file's bytes. Raises FontError."""
    if len(data) > MAX_FILE:
        raise FontError("The font file is too big to read.")
    kind = sniff(data)
    if kind is None:
        raise FontError("Not a font file.")
    if kind == "woff":
        tables = _woff_tables(data)
    elif kind == "woff2":
        tables = _woff2_tables(data)
    else:
        offset = 0
        if kind == "ttc":
            if len(data) < 16:
                raise FontError("Damaged font collection.")
            n = struct.unpack_from(">I", data, 8)[0]
            if n < 1:
                raise FontError("Empty font collection.")
            offset = struct.unpack_from(">I", data, 12)[0]
        tables = _sfnt_tables(data, offset)
    info = FontInfo(format=kind)
    if b"name" in tables:
        info.names = parse_name(tables[b"name"])
    if b"OS/2" in tables:
        _parse_os2(tables[b"OS/2"], info)
    if b"fvar" in tables:
        info.weight_range = parse_fvar(tables[b"fvar"])
    if not info.names and info.weight_class is None:
        raise FontError("The font has no name table.")
    return info


def _slice(data: bytes, off: int, length: int) -> bytes:
    if off < 0 or length < 0 or off + length > len(data):
        raise FontError("Damaged font (a table points outside the file).")
    return data[off:off + length]


def _sfnt_tables(data: bytes, base: int) -> dict[bytes, bytes]:
    if base + 12 > len(data):
        raise FontError("Damaged font (too short).")
    num = struct.unpack_from(">H", data, base + 4)[0]
    if num > 512 or base + 12 + 16 * num > len(data):
        raise FontError("Damaged font (table directory).")
    out = {}
    for i in range(num):
        tag, _sum, off, length = struct.unpack_from(">4sIII", data, base + 12 + 16 * i)
        if tag in WANTED:
            out[tag] = _slice(data, off, length)
    return out


def _woff_tables(data: bytes) -> dict[bytes, bytes]:
    if len(data) < 44:
        raise FontError("Damaged WOFF font.")
    num = struct.unpack_from(">H", data, 12)[0]
    if num > 512 or 44 + 20 * num > len(data):
        raise FontError("Damaged WOFF font (table directory).")
    out = {}
    for i in range(num):
        tag, off, comp, orig, _sum = struct.unpack_from(">4sIIII", data, 44 + 20 * i)
        if tag not in WANTED:
            continue
        raw = _slice(data, off, comp)
        if orig > MAX_DECOMPRESSED:
            raise FontError("Damaged WOFF font (a table is too big).")
        if comp < orig:
            d = zlib.decompressobj()
            try:
                raw = d.decompress(raw, orig)
            except zlib.error:
                raise FontError("Damaged WOFF font (bad compression).") from None
        if len(raw) != orig:
            raise FontError("Damaged WOFF font (table size).")
        out[tag] = raw
    return out


def _base128(data: bytes, pos: int) -> tuple[int, int]:
    """WOFF2 UIntBase128 at pos -> (value, new pos)."""
    acc = 0
    for i in range(5):
        if pos >= len(data):
            raise FontError("Damaged WOFF2 font (directory).")
        b = data[pos]
        pos += 1
        if i == 0 and b == 0x80:
            raise FontError("Damaged WOFF2 font (directory).")
        if acc & 0xFE000000:
            raise FontError("Damaged WOFF2 font (directory).")
        acc = (acc << 7) | (b & 0x7F)
        if not b & 0x80:
            return acc, pos
    raise FontError("Damaged WOFF2 font (directory).")


def _u255(data: bytes, pos: int) -> tuple[int, int]:
    """WOFF2 255UInt16 at pos -> (value, new pos)."""
    if pos >= len(data):
        raise FontError("Damaged WOFF2 font.")
    code = data[pos]
    if code == 253:
        if pos + 3 > len(data):
            raise FontError("Damaged WOFF2 font.")
        return struct.unpack_from(">H", data, pos + 1)[0], pos + 3
    if pos + 2 > len(data) and code in (254, 255):
        raise FontError("Damaged WOFF2 font.")
    if code == 255:
        return data[pos + 1] + 253, pos + 2
    if code == 254:
        return data[pos + 1] + 506, pos + 2
    return code, pos + 1


def _woff2_tables(data: bytes) -> dict[bytes, bytes]:
    if len(data) < 48:
        raise FontError("Damaged WOFF2 font.")
    flavor, _length, num, _res, total_sfnt, comp_size = struct.unpack_from(">4sIHHII", data, 4)
    if num == 0 or num > 512:
        raise FontError("Damaged WOFF2 font (table count).")
    pos = 48
    entries: list[tuple[bytes, int]] = []           # (tag, length in the decompressed stream)
    for _ in range(num):
        if pos >= len(data):
            raise FontError("Damaged WOFF2 font (directory).")
        flags = data[pos]
        pos += 1
        idx = flags & 0x3F
        version = flags >> 6
        if idx == 63:
            tag = _slice(data, pos, 4)
            pos += 4
        elif idx < len(WOFF2_TAGS):
            tag = WOFF2_TAGS[idx]
        else:
            raise FontError("Damaged WOFF2 font (unknown table index).")
        orig, pos = _base128(data, pos)
        length = orig
        transformed = (version != 3) if tag in (b"glyf", b"loca") else (version != 0)
        if transformed:
            length, pos = _base128(data, pos)
        entries.append((tag, length))
    if flavor == b"ttcf":                            # skip the collection directory
        if pos + 4 > len(data):
            raise FontError("Damaged WOFF2 collection.")
        pos += 4
        nfonts, pos = _u255(data, pos)
        for _ in range(min(nfonts, 256)):
            n, pos = _u255(data, pos)
            pos += 4
            for _ in range(n):
                _i, pos = _u255(data, pos)
    stream = _slice(data, pos, comp_size)
    # Where each wanted table sits in the decompressed stream (tables follow each other, no padding).
    spans: dict[bytes, tuple[int, int]] = {}
    off = 0
    for tag, length in entries:
        if tag in WANTED:
            spans[tag] = (off, length)
        off += length
    if not spans:
        return {}
    need = max(o + n for o, n in spans.values())
    if need > MAX_DECOMPRESSED:
        raise FontError("Damaged WOFF2 font (too big).")
    import brotli                                      # comes with yt-dlp[default]; already installed
    d = brotli.Decompressor()
    out = b""
    try:
        out = d.process(stream, output_buffer_limit=need)
        while len(out) < need and not d.is_finished():
            more = d.process(b"", output_buffer_limit=need - len(out))
            if not more:
                break
            out += more
    except brotli.error:
        raise FontError("Damaged WOFF2 font (bad compression).") from None
    if len(out) < need:
        raise FontError("Damaged WOFF2 font (stream too short).")
    return {tag: out[o:o + n] for tag, (o, n) in spans.items()}


def _decode(platform: int, encoding: int, raw: bytes) -> str | None:
    try:
        if platform in (0, 3):
            return raw.decode("utf-16-be", errors="replace")
        if platform == 1 and encoding == 0:
            return raw.decode("mac_roman", errors="replace")
    except (UnicodeDecodeError, LookupError):
        return None
    return None


def parse_name(t: bytes) -> dict[str, str]:
    """The name table's useful strings, English first (Windows en-US, then Unicode, then Mac)."""
    if len(t) < 6:
        return {}
    _fmt, count, string_off = struct.unpack_from(">HHH", t, 0)
    best: dict[int, tuple[int, str]] = {}
    for i in range(min(count, 2000)):
        p = 6 + 12 * i
        if p + 12 > len(t):
            break
        plat, enc, lang, nid, length, off = struct.unpack_from(">HHHHHH", t, p)
        if nid not in NAME_IDS:
            continue
        start = string_off + off
        if start + length > len(t):
            continue
        text = _decode(plat, enc, t[start:start + length])
        if not text:
            continue
        text = "".join(ch for ch in text if ch.isprintable() or ch == " ").strip()[:MAX_NAME_LEN]
        if not text:
            continue
        rank = (0 if (plat == 3 and lang == 0x0409) else 1 if (plat == 3 and lang & 0xFF == 0x09)
                else 2 if plat == 0 else 3 if (plat == 1 and lang == 0) else 4)
        if nid not in best or rank < best[nid][0]:
            best[nid] = (rank, text)
    return {NAME_IDS[k]: v for k, (_r, v) in best.items()}


def _parse_os2(t: bytes, info: FontInfo) -> None:
    if len(t) >= 6:
        w = struct.unpack_from(">H", t, 4)[0]
        info.weight_class = w if 1 <= w <= 1000 else None
    if len(t) >= 64:
        info.vendor = "".join(chr(c) for c in t[58:62] if 32 < c < 127)
        info.italic = bool(struct.unpack_from(">H", t, 62)[0] & 1)


def parse_fvar(t: bytes) -> tuple[int, int] | None:
    """(min, max) of the wght axis of a variable font, or None."""
    if len(t) < 16:
        return None
    _maj, _min, axes_off, _res, count, size = struct.unpack_from(">HHHHHH", t, 0)
    if size < 20:
        return None
    for i in range(min(count, 64)):
        p = axes_off + i * size
        if p + 20 > len(t):
            break
        tag, lo, _df, hi = struct.unpack_from(">4siii", t, p)
        if tag == b"wght":
            lo_v, hi_v = round(lo / 65536), round(hi / 65536)
            if 1 <= lo_v <= hi_v <= 1000:
                return lo_v, hi_v
    return None
