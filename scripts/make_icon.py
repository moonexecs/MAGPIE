"""
Build MAGPIE's icons from the logo artwork (the blue magpie).

    .venv\\Scripts\\python.exe scripts\\make_icon.py

Source:  backend/magpie/assets/logo.png (RGBA, any aspect ratio)
Writes:
  - backend/magpie/assets/magpie.ico   window, taskbar, desktop shortcut
    (PNG frames 16-256; Windows Vista+ reads PNG icon frames)
  - frontend/src/assets/logo-64.png          the logo in the app's header (64 px tall, not padded)
  - frontend/index.html favicon               a 32 px PNG inlined as a data: URI
    (a real favicon request would arrive without the session cookie and be refused)

Each size is the logo scaled to fit (aspect kept) and centred on a transparent square.
Scaling is done by the ffmpeg MAGPIE already uses, so there is no extra dependency.
Run frontend's `npm run build` afterwards so the built app picks up the new header logo.
"""
from __future__ import annotations

import base64
import re
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from magpie.engine.tools import find_tools  # noqa: E402

SRC = ROOT / "backend" / "magpie" / "assets" / "logo.png"
ICO = ROOT / "backend" / "magpie" / "assets" / "magpie.ico"
HEADER_PNG = ROOT / "frontend" / "src" / "assets" / "logo-64.png"
INDEX_HTML = ROOT / "frontend" / "index.html"
SIZES = (16, 24, 32, 48, 64, 128, 256)


def render(ffmpeg: str, size: int, square: bool = True) -> bytes:
    """The logo fitted into a size x size transparent square (or just size px tall), as PNG bytes."""
    if square:
        vf = (f"scale={size}:{size}:force_original_aspect_ratio=decrease:flags=lanczos,"
              f"pad={size}:{size}:(ow-iw)/2:(oh-ih)/2:color=0x00000000,format=rgba")
    else:
        vf = f"scale=-1:{size}:flags=lanczos,format=rgba"
    out = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(SRC), "-vf", vf,
         "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "-"],
        capture_output=True, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert out.stdout[:8] == b"\x89PNG\r\n\x1a\n", "ffmpeg did not return a PNG"
    return out.stdout


def build_ico(images: dict[int, bytes]) -> bytes:
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries, data = b"", b""
    for s, png in images.items():
        dim = 0 if s >= 256 else s
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png), offset + len(data))
        data += png
    return header + entries + data


def main() -> None:
    ffmpeg = find_tools().ffmpeg
    if not ffmpeg:
        sys.exit("ffmpeg not found (run setup.ps1)")
    images = {s: render(ffmpeg, s) for s in SIZES}
    ICO.write_bytes(build_ico(images))
    print(f"wrote {ICO} ({ICO.stat().st_size} bytes)")

    HEADER_PNG.parent.mkdir(parents=True, exist_ok=True)
    HEADER_PNG.write_bytes(render(ffmpeg, 64, square=False))
    print(f"wrote {HEADER_PNG}")

    uri = "data:image/png;base64," + base64.b64encode(images[32]).decode("ascii")
    html = INDEX_HTML.read_text(encoding="utf-8")
    new = re.sub(r'<link rel="icon"[^>]*>', f'<link rel="icon" type="image/png" href="{uri}" />', html, count=1)
    INDEX_HTML.write_text(new, encoding="utf-8")
    print(f"updated favicon in {INDEX_HTML}")


if __name__ == "__main__":
    main()
