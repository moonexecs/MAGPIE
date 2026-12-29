"""
Synthetic test clips for the Clip Trimmer, made with ffmpeg's lavfi
sources (no downloads). Usage:

    .venv\\Scripts\\python.exe scripts\\make_trim_samples.py [out_folder]

Default folder: test-output/phase7/samples. Each clip imitates a real game /
phone recording the Trimmer must handle:

  game_1080p60.mp4    30 s 1080p60 H.264 + AAC, busy picture (hard to compress, like gameplay)
  two_tracks.mkv      20 s 1080p60 H.264 + two AAC tracks ("Game" + "Mic"), like OBS/ShadowPlay
  hevc_1080p.mp4      15 s 1080p30 HEVC + AAC (WebView2 can't play it: needs the preview proxy)
  hdr10_hevc.mkv      10 s 1080p 10-bit HEVC tagged HDR10 (bt2020 + PQ) + AAC
  vfr.mp4             15 s H.264 with a variable frame rate (60 fps, then 20 fps)
  long_720p.mp4       10 min 720p30 low-detail H.264 (the "can't fit in 10 MB at 480p" case is 40 min; see tests)
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from magpie.engine.tools import find_tools  # noqa: E402

# A busy picture: moving test pattern (it shows a running clock) + film-grain noise.
# (drawtext needs a fontconfig file the Gyan build doesn't ship, so no text overlay.)
BUSY = ("testsrc2=s={w}x{h}:r={r}:d={d},"
        "noise=alls=10:allf=t+u")


def run(ff: str, args: list[str], out: Path) -> None:
    if out.exists():
        print(f"exists  {out.name}")
        return
    print(f"making  {out.name}")
    subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-y", *args, str(out)], check=True)


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "test-output" / "phase7" / "samples"
    out.mkdir(parents=True, exist_ok=True)
    ff = find_tools(None, None).ffmpeg
    if not ff:
        print("ffmpeg not found")
        return 1
    sine = "sine=frequency={f}:sample_rate=48000:duration={d}"

    run(ff, ["-f", "lavfi", "-i", BUSY.format(w=1920, h=1080, r=60, d=30),
             "-f", "lavfi", "-i", sine.format(f=440, d=30),
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-movflags", "+faststart"], out / "game_1080p60.mp4")

    run(ff, ["-f", "lavfi", "-i", BUSY.format(w=1920, h=1080, r=60, d=20),
             "-f", "lavfi", "-i", sine.format(f=330, d=20),
             "-f", "lavfi", "-i", sine.format(f=990, d=20),
             "-map", "0:v", "-map", "1:a", "-map", "2:a",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "160k", "-ac", "2",
             "-metadata:s:a:0", "title=Game", "-metadata:s:a:1", "title=Mic",
             "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=eng"], out / "two_tracks.mkv")

    run(ff, ["-f", "lavfi", "-i", BUSY.format(w=1920, h=1080, r=30, d=15),
             "-f", "lavfi", "-i", sine.format(f=550, d=15),
             "-c:v", "libx265", "-preset", "fast", "-crf", "26", "-pix_fmt", "yuv420p", "-tag:v", "hvc1",
             "-x265-params", "log-level=error",
             "-c:a", "aac", "-b:a", "160k", "-ac", "2"], out / "hevc_1080p.mp4")

    run(ff, ["-f", "lavfi", "-i", "smptehdbars=s=1920x1080:r=30:d=10",
             "-f", "lavfi", "-i", sine.format(f=660, d=10),
             "-vf", "format=yuv420p10le",
             "-c:v", "libx265", "-preset", "fast", "-crf", "24", "-pix_fmt", "yuv420p10le",
             "-x265-params", "log-level=error:hdr10=1:colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc:"
                             "master-display=G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)L(10000000,1):"
                             "max-cll=1000,400",
             "-color_primaries", "bt2020", "-color_trc", "smpte2084", "-colorspace", "bt2020nc",
             "-c:a", "aac", "-b:a", "128k", "-ac", "2"], out / "hdr10_hevc.mkv")

    # VFR: 60 fps for 5 s, then every third frame (20 fps) -> timestamps kept as they are.
    run(ff, ["-f", "lavfi", "-i", BUSY.format(w=1280, h=720, r=60, d=15),
             "-f", "lavfi", "-i", sine.format(f=770, d=15),
             "-vf", "select='lt(t,5)+not(mod(n,3))'", "-fps_mode", "vfr",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-movflags", "+faststart"], out / "vfr.mp4")

    run(ff, ["-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=600",
             "-f", "lavfi", "-i", sine.format(f=220, d=600),
             "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "96k", "-ac", "2", "-movflags", "+faststart"], out / "long_720p.mp4")
    print("done:", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
