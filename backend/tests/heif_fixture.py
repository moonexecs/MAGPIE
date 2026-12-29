"""
Build small, real HEIC files for the tests (ffmpeg can't write HEIF itself).

  make_heic(ffmpeg, path, grid=False)

HEVC frames come from ffmpeg/libx265 (muxed into a one-sample MP4, from which
the hvcC configuration box and the sample bytes are lifted). They are then
wrapped in the HEIF item structure iPhones use:

  single   one 'hvc1' image item (the primary item)
  grid     a 'grid' primary item made of 2x2 'hvc1' tiles ('dimg' references),
           which is how iPhone photos are stored (512x512 tiles)

Boxes follow ISO/IEC 23008-12 (HEIF) / 14496-12 (ISOBMFF). Test-only code.
"""
from __future__ import annotations

import struct
import subprocess
from pathlib import Path


def _box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", 8 + len(payload)) + kind + payload


def _full(kind: bytes, version: int, flags: int, payload: bytes) -> bytes:
    return _box(kind, struct.pack(">I", (version << 24) | flags) + payload)


def _children(data: bytes):
    i = 0
    while i + 8 <= len(data):
        size, kind = struct.unpack(">I4s", data[i:i + 8])
        yield kind, data[i + 8:i + size], i
        i += size


def _find(data: bytes, path: list[bytes]) -> bytes:
    """Payload of the box at path (container boxes only; stsd/hvc1 handled by the caller)."""
    for kind in path:
        for k, payload, _ in _children(data):
            if k == kind:
                data = payload
                break
        else:
            raise ValueError(f"box {kind!r} not found")
    return data


def _hevc_frame(ffmpeg: str, work: Path, w: int, h: int, color: str) -> tuple[bytes, bytes]:
    """(hvcC box bytes, one length-prefixed HEVC sample) for a w x h still picture."""
    mp4 = work / f"tile-{color}-{w}x{h}.mp4"
    subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                    "-i", f"testsrc2=s={w}x{h}:d=1,drawbox=c={color}:t=8", "-frames:v", "1",
                    "-c:v", "libx265", "-x265-params", "log-level=error", "-pix_fmt", "yuv420p",
                    "-tag:v", "hvc1", str(mp4)], check=True, capture_output=True)
    data = mp4.read_bytes()
    mp4.unlink()
    stbl = _find(data, [b"moov", b"trak", b"mdia", b"minf", b"stbl"])
    stsd = _find(stbl, [b"stsd"])
    entry = stsd[8:]                                   # skip version/flags + entry_count
    hvc1 = entry[8:]                                   # skip size + 'hvc1'
    hvcc = None
    for k, payload, _ in _children(hvc1[78:]):         # VisualSampleEntry fields are 78 bytes
        if k == b"hvcC":
            hvcc = _box(b"hvcC", payload)
    if hvcc is None:
        raise ValueError("no hvcC")
    stsz = _find(stbl, [b"stsz"])
    sample_size = struct.unpack(">I", stsz[4:8])[0] or struct.unpack(">I", stsz[12:16])[0]
    stco = _find(stbl, [b"stco"])
    offset = struct.unpack(">I", stco[8:12])[0]
    return hvcc, data[offset:offset + sample_size]


def make_heic(ffmpeg: str, path: Path, grid: bool = False) -> Path:
    """Write a HEIC file: 256x128 single image, or a 2x2 grid of 128x64 tiles (= 256x128)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    work = path.parent
    if grid:
        tiles = [_hevc_frame(ffmpeg, work, 128, 64, c) for c in ("red", "green", "blue", "yellow")]
        hvcc = tiles[0][0]
        samples = [t[1] for t in tiles]
        out_w, out_h, tile_w, tile_h = 256, 128, 128, 64
    else:
        hvcc, sample = _hevc_frame(ffmpeg, work, 256, 128, "red")
        samples = [sample]
        out_w, out_h, tile_w, tile_h = 256, 128, 256, 128

    # Item ids: tiles 1..n; the grid (if any) is n+1 and primary.
    n = len(samples)
    grid_id = n + 1 if grid else None
    primary = grid_id or 1
    grid_data = struct.pack(">BBBBHH", 0, 0, 1, 1, out_w, out_h) if grid else b""

    def infe(item_id: int, kind: bytes, hidden: bool = False) -> bytes:
        return _full(b"infe", 2, 1 if hidden else 0, struct.pack(">HH", item_id, 0) + kind + b"\0")

    items = [infe(i + 1, b"hvc1", hidden=grid) for i in range(n)]
    if grid:
        items.append(infe(grid_id, b"grid"))
    iinf = _full(b"iinf", 0, 0, struct.pack(">H", len(items)) + b"".join(items))
    hdlr = _full(b"hdlr", 0, 0, struct.pack(">I", 0) + b"pict" + b"\0" * 12 + b"\0")
    pitm = _full(b"pitm", 0, 0, struct.pack(">H", primary))
    ispe_tile = _full(b"ispe", 0, 0, struct.pack(">II", tile_w, tile_h))
    ispe_out = _full(b"ispe", 0, 0, struct.pack(">II", out_w, out_h))
    ipco = _box(b"ipco", hvcc + ispe_tile + (ispe_out if grid else b""))
    assoc = [struct.pack(">HB", i + 1, 2) + bytes([0x80 | 1, 2]) for i in range(n)]   # hvcC essential, ispe
    if grid:
        assoc.append(struct.pack(">HB", grid_id, 1) + bytes([3]))
    ipma = _full(b"ipma", 0, 0, struct.pack(">I", len(assoc)) + b"".join(assoc))
    iprp = _box(b"iprp", ipco + ipma)
    iref = b""
    if grid:
        dimg = _box(b"dimg", struct.pack(">HH", grid_id, n) + b"".join(struct.pack(">H", i + 1) for i in range(n)))
        iref = _full(b"iref", 0, 0, dimg)

    extents = list(samples) + ([grid_data] if grid else [])
    ids = list(range(1, n + 1)) + ([grid_id] if grid else [])

    def iloc(offsets: list[int]) -> bytes:
        body = bytes([0x44, 0x00]) + struct.pack(">H", len(ids))
        for item_id, off, data in zip(ids, offsets, extents):
            body += struct.pack(">HHHII", item_id, 0, 1, off, len(data))
        return _full(b"iloc", 0, 0, body)

    ftyp = _box(b"ftyp", b"heic" + struct.pack(">I", 0) + b"mif1heic")

    def build(offsets: list[int]) -> bytes:
        meta = _full(b"meta", 0, 0, hdlr + pitm + iinf + iref + iloc(offsets) + iprp)
        return ftyp + meta

    head = build([0] * len(ids))                     # same size whatever the offsets are
    pos = len(head) + 8                              # + mdat header
    offsets = []
    for data in extents:
        offsets.append(pos)
        pos += len(data)
    path.write_bytes(build(offsets) + _box(b"mdat", b"".join(extents)))
    return path
