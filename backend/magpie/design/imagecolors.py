"""
The colours of a logo or a hero image (Design Ripper), shown apart from the page's
palette as "logo colours".

  bitmap  FFmpeg (already installed) shrinks the picture to at most 64×64 RGBA and hands
          back the raw pixels; they are counted in 32-level buckets (transparent pixels
          skipped), then near colours are merged in CIELAB. Shares are of the visible pixels.
          (FFmpeg's palettegen picks colours but says nothing about how much of the picture
          each covers, so the counting is done here.)
  SVG     no decoder in this FFmpeg build: the colours written in the SVG itself (fill,
          stroke, stop-color, style="...") are counted; a shape with no fill is black.
"""
from __future__ import annotations

import re
import subprocess
from collections import Counter
from pathlib import Path

from . import color as C

SIZE = 64
MAX_COLORS = 6
IMAGE_DE = 8.0            # pixels of one flat colour vary (anti-aliasing, JPEG): merge more loosely


def from_pixels(rgba: bytes, max_colors: int = MAX_COLORS) -> list[tuple[C.RGBA, float]]:
    buckets: Counter = Counter()
    sums: dict[tuple[int, int, int], list[int]] = {}
    for i in range(0, len(rgba) - 3, 4):
        r, g, b, a = rgba[i], rgba[i + 1], rgba[i + 2], rgba[i + 3]
        if a < 128:
            continue
        k = (r >> 3, g >> 3, b >> 3)
        buckets[k] += 1
        acc = sums.setdefault(k, [0, 0, 0])
        acc[0] += r
        acc[1] += g
        acc[2] += b
    total = sum(buckets.values())
    if not total:
        return []
    sw = []
    for k, n in buckets.most_common(64):
        r, g, b = (round(x / n) for x in sums[k])
        sw.append(C.Swatch(C.RGBA(r, g, b), count=n))
    merged = C.merge(sw, 0, de=IMAGE_DE)
    out = [(s.color, s.count / total) for s in sorted(merged, key=lambda s: -s.count)]
    return [(c, share) for c, share in out if share >= 0.02][:max_colors]


_SVG_PAINT = re.compile(r"""(?:fill|stroke|stop-color|flood-color|color)\s*(?:=\s*["']|:\s*)([^"';>]+)""", re.I)


def from_svg(text: str, max_colors: int = MAX_COLORS) -> list[tuple[C.RGBA, float]]:
    counts: Counter = Counter()
    for m in _SVG_PAINT.finditer(text or ""):
        for c in C.find_colors(m.group(1)):
            if c.a > 0.01:
                counts[C.RGBA(c.r, c.g, c.b)] += 1
    if not counts and re.search(r"<(path|rect|circle|polygon|ellipse|text)\b", text or "", re.I):
        counts[C.RGBA(0, 0, 0)] = 1                         # SVG's default fill
    total = sum(counts.values())
    if not total:
        return []
    sw = [C.Swatch(c, count=n) for c, n in counts.items()]
    merged = C.merge(sw, 0, de=C.MERGE_DE)
    return [(s.color, s.count / total) for s in sorted(merged, key=lambda s: -s.count)][:max_colors]


def from_file(ffmpeg: str | None, path: Path, kind: str | None) -> list[tuple[C.RGBA, float]]:
    """Colours of a cached image file ([] when it can't be read)."""
    try:
        if kind == "svg":
            return from_svg(path.read_text(encoding="utf-8", errors="replace")[:2_000_000])
        if not ffmpeg:
            return []
        from ..engine.tools import NO_WINDOW
        vf = f"scale={SIZE}:{SIZE}:force_original_aspect_ratio=decrease:flags=area,format=rgba"
        r = subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-i", str(path), "-vf", vf, "-frames:v", "1",
                            "-f", "rawvideo", "-"], capture_output=True, timeout=30, creationflags=NO_WINDOW)
        if r.returncode != 0 or not r.stdout:
            return []
        return from_pixels(r.stdout[: SIZE * SIZE * 4])
    except (OSError, subprocess.SubprocessError):
        return []
