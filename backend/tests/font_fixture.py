"""
Tiny font files for the Design Ripper tests, built here so nothing is downloaded
(like heif_fixture.py). They hold only what fontfile.py reads: a `name` table, an
`OS/2` table, optionally an `fvar` wght axis, plus a filler table so offsets are real.

  sfnt(...)   a TTF ("\\0\\1\\0\\0") or OTF ("OTTO") file
  woff(...)   the same tables, zlib-compressed per table (WOFF 1.0)
  woff2(...)  the same tables in one Brotli stream (WOFF 2.0, null transforms)
"""
from __future__ import annotations

import struct
import zlib

import brotli


def name_table(names: dict[int, str], mac_family: str | None = None) -> bytes:
    recs: list[tuple[int, int, int, int, bytes]] = []
    for nid, text in sorted(names.items()):
        recs.append((3, 1, 0x0409, nid, text.encode("utf-16-be")))
    if mac_family:
        recs.append((1, 0, 0, 1, mac_family.encode("mac_roman")))
    recs.sort(key=lambda r: (r[0], r[1], r[2], r[3]))
    head_len = 6 + 12 * len(recs)
    out, data = b"", b""
    for plat, enc, lang, nid, raw in recs:
        out += struct.pack(">HHHHHH", plat, enc, lang, nid, len(raw), len(data))
        data += raw
    return struct.pack(">HHH", 0, len(recs), head_len) + out + data


def os2_table(weight: int = 400, italic: bool = False, vendor: bytes = b"TEST") -> bytes:
    t = bytearray(96)
    struct.pack_into(">HhHH", t, 0, 4, 500, weight, 5)
    t[58:62] = vendor
    struct.pack_into(">H", t, 62, 0x01 if italic else 0x40)
    return bytes(t)


def fvar_table(lo: int, default: int, hi: int) -> bytes:
    head = struct.pack(">HHHHHHHH", 1, 0, 16, 2, 1, 20, 0, 8)
    axis = struct.pack(">4siiiHH", b"wght", lo << 16, default << 16, hi << 16, 0, 256)
    return head + axis


def tables(family: str = "Playfair Display", style: str = "Bold", weight: int = 700, italic: bool = False,
           extra: dict[int, str] | None = None, variable: tuple[int, int, int] | None = None,
           mac_family: str | None = None) -> dict[bytes, bytes]:
    names = {1: family, 2: style, 4: f"{family} {style}", 5: "Version 1.100", 8: "Test Foundry", 9: "A. Designer",
             0: "Copyright 2026 Test", 13: "SIL Open Font License 1.1", 14: "https://openfontlicense.org"}
    names.update(extra or {})
    t = {b"cmap": b"\x00\x00\x00\x01" + b"\xAB" * 37, b"name": name_table(names, mac_family),
         b"OS/2": os2_table(weight, italic)}
    if variable:
        t[b"fvar"] = fvar_table(*variable)
    return t


def _checksum(data: bytes) -> int:
    data += b"\0" * (-len(data) % 4)
    return sum(struct.unpack(f">{len(data) // 4}I", data)) & 0xFFFFFFFF


def sfnt(t: dict[bytes, bytes] | None = None, otf: bool = False) -> bytes:
    t = t if t is not None else tables()
    tags = sorted(t)
    n = len(tags)
    es = max(0, n.bit_length() - 1)
    sr = (1 << es) * 16
    head = (b"OTTO" if otf else b"\x00\x01\x00\x00") + struct.pack(">HHHH", n, sr, es, n * 16 - sr)
    off = 12 + 16 * n
    recs, body = b"", b""
    for tag in tags:
        data = t[tag]
        recs += struct.pack(">4sIII", tag, _checksum(data), off + len(body), len(data))
        body += data + b"\0" * (-len(data) % 4)
    return head + recs + body


def woff(t: dict[bytes, bytes] | None = None, otf: bool = False) -> bytes:
    t = t if t is not None else tables()
    tags = sorted(t)
    n = len(tags)
    off = 44 + 20 * n
    dir_, body = b"", b""
    for tag in tags:
        raw = t[tag]
        comp = zlib.compress(raw)
        stored = comp if len(comp) < len(raw) else raw
        dir_ += struct.pack(">4sIIII", tag, off + len(body), len(stored), len(raw), _checksum(raw))
        body += stored + b"\0" * (-len(stored) % 4)
    total = 44 + len(dir_) + len(body)
    sfnt_size = 12 + 16 * n + sum(len(v) + (-len(v) % 4) for v in t.values())
    header = b"wOFF" + (b"OTTO" if otf else b"\x00\x01\x00\x00") + struct.pack(
        ">IHHIHHIIIII", total, n, 0, sfnt_size, 1, 0, 0, 0, 0, 0, 0)
    return header + dir_ + body


def _base128(v: int) -> bytes:
    out = [v & 0x7F]
    v >>= 7
    while v:
        out.insert(0, 0x80 | (v & 0x7F))
        v >>= 7
    return bytes(out)


KNOWN = {b"cmap": 0, b"name": 5, b"OS/2": 6, b"fvar": 47}


def woff2(t: dict[bytes, bytes] | None = None, arbitrary: bytes | None = b"ZZZZ") -> bytes:
    t = dict(t if t is not None else tables())
    if arbitrary:
        t[arbitrary] = b"filler of an arbitrary table"
    order = [b"cmap"] + ([arbitrary] if arbitrary else []) + [k for k in t if k not in (b"cmap", arbitrary)]
    dir_ = b""
    stream = b""
    for tag in order:
        idx = KNOWN.get(tag)
        dir_ += bytes([idx]) if idx is not None else bytes([63]) + tag
        dir_ += _base128(len(t[tag]))
        stream += t[tag]
    comp = brotli.compress(stream)
    total = 48 + len(dir_) + len(comp)
    total += -total % 4
    sfnt_size = 12 + 16 * len(t) + sum(len(v) + (-len(v) % 4) for v in t.values())
    header = b"wOF2" + b"\x00\x01\x00\x00" + struct.pack(">IHHIIHHIIIII", total, len(t), 0, sfnt_size, len(comp),
                                                           1, 0, 0, 0, 0, 0, 0)
    body = header + dir_ + comp
    return body + b"\0" * (total - len(body))
