"""
Build the MAGPIE that goes to other people:  release/MAGPIE/ (the program) and, when Inno Setup is
installed, release/MAGPIE-Setup.exe (the one file to send).

    .venv-build\\Scripts\\python.exe installer\\build.py

Once, for the build environment (Inno Setup 6 makes the installer: winget install --id JRSoftware.InnoSetup):

    py -3.12 -m venv .venv-build
    .venv-build\\Scripts\\python.exe -m pip install --require-hashes -r requirements-build.txt
    .venv-build\\Scripts\\python.exe -m pip install --require-hashes --no-build-isolation -r requirements.txt
    .venv-build\\Scripts\\python.exe -m pip install --require-hashes -r requirements-package.txt
    .venv-build\\Scripts\\python.exe -m pip uninstall -y mutagen

Only what the program needs goes in: no settings, history, logs, tests, source files or notes. The
last step reads every file of the result and stops if this computer's user name or paths are in it.
"""
from __future__ import annotations

import compileall
import getpass
import hashlib
import importlib.metadata
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STAGE, RELEASE = ROOT / "build" / "stage", ROOT / "release"
APP = RELEASE / "MAGPIE"
sys.path.insert(0, str(ROOT / "backend"))
os.environ["MAGPIE_DATA_DIR"] = str(ROOT / "build" / "data")      # never this user's own MAGPIE data

from magpie import __version__, about                         # noqa: E402
from magpie.engine import tools as toolmod                    # noqa: E402

NUMBERS = (1, 1, 0, 0)            # Windows wants four numbers next to the version text
SITE = Path(importlib.metadata.distribution("yt-dlp").locate_file(""))


def step(text: str) -> None:
    print(f"\n== {text}", flush=True)


def version_file(name: str, what: str) -> None:
    (STAGE / f"version-{name}.txt").write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={NUMBERS}, prodvers={NUMBERS}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1),
  kids=[StringFileInfo([StringTable('040904B0', [
    StringStruct('CompanyName', 'moonexe'), StringStruct('FileDescription', {what!r}),
    StringStruct('FileVersion', {__version__!r}), StringStruct('ProductName', 'MAGPIE'),
    StringStruct('ProductVersion', {__version__!r})])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])])
""", encoding="utf-8")


def licence_texts() -> str:
    """The licences ask for their full text to travel with the program: all of them, in one file."""
    parts = [about.notices_text(without=("Mutagen",)).rstrip(), "", "Full licence texts", "=================="]

    def add(name: str, text: str) -> None:
        parts.extend(["", "-" * 78, name, "-" * 78, text.strip()])
    ffmpeg = Path(TOOLS.ffmpeg).parent.parent
    readme = (ffmpeg / "README.txt").read_text(encoding="utf-8", errors="replace")
    source = re.search(r"Source Code: (\S+)", readme)
    libs = readme.partition("external libraries' versions:")[2].strip()      # what is built into ffmpeg.exe
    add("FFmpeg + ffprobe " + (toolmod.tool_version(TOOLS.ffmpeg) or ""),
        (f"Unchanged build from https://www.gyan.dev/ffmpeg/builds/\nSource code: {source[1] if source else 'https://ffmpeg.org'}\n\n")
        + (f"Libraries built into it, with their versions:\n\n{libs}\n\n" if libs else "")
        + (ffmpeg / "LICENSE").read_text(encoding="utf-8", errors="replace"))
    add("Deno", "MIT License\n\nCopyright 2018-2026 the Deno authors\n\n" + MIT)
    for f in sorted(Path(sys.base_prefix).glob("LICENSE*")):
        add("Python", f.read_text(encoding="utf-8", errors="replace"))
    for n in about.NOTICES:
        if n.get("package"):
            try:
                files = importlib.metadata.distribution(n["package"]).files or []
            except importlib.metadata.PackageNotFoundError:
                continue
            texts = [Path(f.locate()).read_text(encoding="utf-8", errors="replace") for f in files
                     if ".dist-info" in str(f) and re.match(r"(LICEN[CS]E|COPYING|NOTICE)", Path(f).name, re.I)]
        elif n.get("npm"):
            texts = [f.read_text(encoding="utf-8", errors="replace")
                     for f in (ROOT / "frontend" / "node_modules" / n["npm"]).glob("LICENSE*")]
        else:
            continue
        add(n["name"], "\n\n".join(texts) or f"{n['license']}: see {n['url']}")
    return "\n".join(parts) + "\n"


MIT = """Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
documentation files (the "Software"), to deal in the Software without restriction, including without limitation the
rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit
persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the
Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE
WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE."""


def stage() -> None:
    shutil.rmtree(STAGE, ignore_errors=True)
    STAGE.mkdir(parents=True)
    version_file("MAGPIE", "MAGPIE")
    version_file("helper", "MAGPIE background jobs")
    package = json.loads((ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))
    (STAGE / "package.json").write_text(json.dumps({"dependencies": package["dependencies"]}), encoding="utf-8")
    (STAGE / "THIRD-PARTY-NOTICES.txt").write_text(licence_texts(), encoding="utf-8", newline="\r\n")


def engine(to: Path) -> None:
    """yt-dlp and its challenge solver, compiled (no source files; paths inside are relative)."""
    for name in ("yt_dlp", "yt_dlp_ejs"):
        shutil.copytree(SITE / name, to / name, ignore=shutil.ignore_patterns("__pycache__", "__pyinstaller"))
        for info in SITE.glob(f"{name}-*.dist-info"):
            (to / info.name).mkdir()
            shutil.copy2(info / "METADATA", to / info.name)
        if not compileall.compile_dir(to / name, ddir=name, quiet=1, legacy=True, workers=0):
            raise SystemExit("couldn't compile " + name)
        for f in (to / name).rglob("*.py"):
            f.unlink()


def check_clean() -> None:
    """Nothing of this computer or its user may be inside."""
    user = getpass.getuser()
    secrets = [rf"Users\{user}", f"Users/{user}", rf"Users\\{user}", str(ROOT), ROOT.as_posix(), str(ROOT).replace("\\", "\\\\")]
    try:
        for key in ("user.email", "user.name"):
            secrets.append(subprocess.run(["git", "config", key], capture_output=True, text=True, cwd=ROOT).stdout.strip())
    except OSError:
        pass
    needles = [n.lower() for s in secrets if s for n in (s.encode(), s.encode("utf-16-le"))]
    bad = []
    for f in APP.rglob("*"):
        if f.is_file():
            data = f.read_bytes().lower()
            bad += [f"{f.relative_to(APP)}: {n!r}" for n in needles if n in data]
            if f.suffix.lower() in (".md", ".db", ".log", ".bat", ".ps1", ".map") or f.name in ("settings.json", "archive.txt"):
                bad.append(f"{f.relative_to(APP)}: doesn't belong here")
    if bad:
        raise SystemExit("NOT clean:\n  " + "\n  ".join(bad))
    print(f"clean: {sum(1 for f in APP.rglob('*') if f.is_file())} files, "
          f"{sum(f.stat().st_size for f in APP.rglob('*') if f.is_file()) / 1e6:.0f} MB")


def inno() -> Path | None:
    for base in (os.environ.get("LOCALAPPDATA", "") + r"\Programs", os.environ.get("ProgramFiles(x86)", ""),
                 os.environ.get("ProgramFiles", "")):
        for exe in sorted(Path(base).glob("Inno Setup */ISCC.exe"), reverse=True):
            return exe
    return None


PORTABLE_NOTE = """This is the portable MAGPIE: it needs no installation. Start it with MAGPIE.exe.

It keeps its settings and history in the "data" folder next to this file. To remove MAGPIE, delete this folder.
To update it, unpack the new version and move the "data" folder into it.

Leave this file here: without it, MAGPIE keeps its settings in your Windows profile, like the installed version.
"""


def portable_zip() -> Path:
    """The same program as a zip to unpack and run (config.portable_dir looks for portable.txt)."""
    to = RELEASE / "MAGPIE-Portable.zip"
    with zipfile.ZipFile(to, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        z.writestr("MAGPIE/portable.txt", PORTABLE_NOTE.replace("\n", "\r\n"))
        for f in sorted(APP.rglob("*")):
            if f.is_file():
                z.write(f, "MAGPIE/" + f.relative_to(APP).as_posix())
    return to


def checksums(files: list[Path]) -> None:
    lines = []
    for f in files:
        with f.open("rb") as h:
            lines.append(f"{hashlib.file_digest(h, 'sha256').hexdigest()}  {f.name}")
        print(f"{f}  {f.stat().st_size / 1e6:.0f} MB")
    (RELEASE / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="ascii", newline="\n")


TOOLS = toolmod.find_tools()

if __name__ == "__main__":
    if not (TOOLS.ffmpeg and TOOLS.ffprobe and TOOLS.deno):
        raise SystemExit("FFmpeg or Deno is missing. Run setup.ps1 first.")
    step("The window (npm run build)")
    subprocess.run(["npm.cmd", "run", "build"], cwd=ROOT / "frontend", check=True, stdout=subprocess.DEVNULL)
    step("Licences and version")
    stage()
    step("MAGPIE.exe (PyInstaller)")
    shutil.rmtree(APP, ignore_errors=True)
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--log-level", "WARN",
                    "--distpath", str(RELEASE), "--workpath", str(ROOT / "build" / "pyinstaller"),
                    str(ROOT / "installer" / "MAGPIE.spec")], check=True, cwd=ROOT)
    step("The download engine, FFmpeg and Deno")
    engine(APP / "_internal" / "engine")
    (APP / "_internal" / "tools").mkdir()
    for exe in (TOOLS.ffmpeg, TOOLS.ffprobe, TOOLS.deno):
        shutil.copy2(exe, APP / "_internal" / "tools")
    step("Is anything personal or unneeded inside?")
    check_clean()
    if (iscc := inno()) and "--no-installer" not in sys.argv:
        step("The installer (Inno Setup)")
        subprocess.run([str(iscc), "/Qp", f"/DVersion={__version__}", str(ROOT / "installer" / "MAGPIE.iss")], check=True)
        step("The portable zip and the checksums")
        checksums([RELEASE / "MAGPIE-Setup.exe", portable_zip()])
