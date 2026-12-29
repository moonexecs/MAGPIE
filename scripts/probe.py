"""
Inspect media files with ffprobe and print what matters for DaVinci Resolve:
container, video codec / size / pixel format / frame rate (and whether it's
constant: r_frame_rate == avg_frame_rate), audio codec / sample rate / bit depth,
and duration.

    .venv\\Scripts\\python scripts\\probe.py <file-or-folder> [...]
"""
from __future__ import annotations

import json
import sys
from fractions import Fraction
from pathlib import Path

from magpie.engine import tools as T

MEDIA = {".mp4", ".mov", ".mkv", ".webm", ".wav", ".mp3", ".m4a"}


def _rate(s: str | None) -> Fraction | None:
    try:
        f = Fraction(s)
        return f if f else None
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def probe(ffprobe: str, path: Path) -> dict:
    r = T.run([ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)], 60)
    return json.loads(r.stdout or "{}")


def describe(ffprobe: str, path: Path) -> str:
    d = probe(ffprobe, path)
    fmt = d.get("format", {})
    parts = [f"{path.suffix[1:]:<4}", f"{float(fmt.get('duration') or 0):8.3f}s",
             f"{int(fmt.get('size') or 0) / 1e6:7.1f}MB"]
    for s in d.get("streams", []):
        if s.get("codec_type") == "video" and s.get("disposition", {}).get("attached_pic") != 1:
            r, avg = _rate(s.get("r_frame_rate")), _rate(s.get("avg_frame_rate"))
            cfr = "CFR" if r and avg and r == avg else "VFR?"
            fps = f"{float(avg):.3f}" if avg else "?"
            parts.append(f"V:{s.get('codec_name')}/{s.get('profile', '')} {s.get('width')}x{s.get('height')} "
                         f"{s.get('pix_fmt')} {fps}fps ({s.get('r_frame_rate')} vs {s.get('avg_frame_rate')}) {cfr}")
        elif s.get("codec_type") == "audio":
            bits = s.get("bits_per_raw_sample") or s.get("bits_per_sample") or "-"
            parts.append(f"A:{s.get('codec_name')} {s.get('sample_rate')}Hz {bits}bit {s.get('channels')}ch")
    return "  ".join(parts) + f"   {path.name}"


def main(args: list[str]) -> None:
    ffprobe = T.find_tools().ffprobe
    if not ffprobe:
        raise SystemExit("ffprobe not found")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    for a in args:
        p = Path(a)
        files = sorted(x for x in p.rglob("*") if x.suffix.lower() in MEDIA) if p.is_dir() else [p]
        for f in files:
            print(describe(ffprobe, f))


if __name__ == "__main__":
    main(sys.argv[1:])
