"""
Everything that is different when MAGPIE runs as the installed program (installer/build.py,
PyInstaller) instead of from the project folder.

  MAGPIE.exe               the window
  magpie-helper.exe        the same program with real stdin/stdout: it runs downloads ("worker")
                           and the hidden scan window ("deep")
  _internal/               Python, MAGPIE's own files (config.ROOT points here)
    tools/                 ffmpeg.exe, ffprobe.exe, deno.exe
    engine/                yt-dlp and yt-dlp-ejs as plain files, so they can be replaced

Update engine: there is no pip in the installed program. install_engine() gets the two wheels
from PyPI itself (files.pythonhosted.org, SHA-256 checked against PyPI's answer), unpacks them
into <data folder>/engine/<version>/, tries them in a fresh process, and only then points
engine/current.txt at them. activate() puts that folder first on sys.path at the next start;
every download is a new process, so downloads use it at once. Updates never touch the program
folder, and a newer MAGPIE with a newer engine inside wins over an older update.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable

FROZEN = bool(getattr(sys, "frozen", False))
BUNDLE = Path(getattr(sys, "_MEIPASS", ".")) if FROZEN else None

HELPER = "magpie-helper.exe"
ROLES = {"magpie.worker": "worker", "magpie.ripper.deep": "deep"}
MAX_WHEEL = 64 << 20
FILES_HOST = "https://files.pythonhosted.org/"


def child_command(module: str) -> list[str]:
    """How to start one of MAGPIE's own background programs."""
    if FROZEN:
        return [str(Path(sys.executable).with_name(HELPER)), ROLES[module]]
    from .jobs import worker_python
    return [worker_python(), "-m", module]


def unblock(folder: Path | None = None) -> int:
    """Take Windows' "came from the internet" mark off MAGPIE's own libraries and programs; returns how many had it.

    Unzipping a downloaded portable zip marks every file, and .NET refuses to load marked libraries, so the
    window couldn't open. Python.Runtime.dll goes last: when it has no mark, everything was done before."""
    folder = folder or BUNDLE
    last = folder / "pythonnet" / "runtime" / "Python.Runtime.dll"
    try:
        with open(f"{last}:Zone.Identifier", "rb"):
            pass
    except OSError:
        return 0
    n = 0
    for f in [*(p for p in folder.rglob("*") if p.suffix.lower() in (".dll", ".exe", ".pyd") and p != last), last]:
        try:
            os.remove(f"{f}:Zone.Identifier")
            n += 1
        except OSError:                       # no mark on this one, or the folder can't be written
            pass
    return n


# --- the engine folder ---------------------------------------------------------------------------

def updates_dir() -> Path:
    from . import config
    return config.DATA_DIR / "engine"


def version_in(folder: Path) -> str | None:
    """The yt-dlp version in an engine folder (from its dist-info), None if it isn't complete."""
    if not (folder / "yt_dlp").is_dir() or not (folder / "yt_dlp_ejs").is_dir():
        return None
    for info in folder.glob("yt_dlp-*.dist-info/METADATA"):
        m = re.search(r"^Version: (\S+)", info.read_text(encoding="utf-8", errors="replace"), re.M)
        if m:
            return m.group(1)
    return None


def engine_dir(bundled: Path | None = None, updates: Path | None = None) -> Path:
    """The engine to use: the last update, unless MAGPIE itself came with a newer one."""
    from .updater import parse_version
    bundled = bundled or BUNDLE / "engine"
    updates = updates or updates_dir()
    try:
        name = (updates / "current.txt").read_text(encoding="ascii").strip()
        folder = updates / name
        if re.fullmatch(r"[\w.]+", name) and (v := version_in(folder)) \
                and parse_version(v) >= parse_version(version_in(bundled) or ""):
            return folder
    except (OSError, ValueError):
        pass
    return bundled


def engine_version() -> str | None:
    return version_in(engine_dir())


def activate() -> None:
    """First thing at every start of the installed program: make `import yt_dlp` find the right engine."""
    if FROZEN:
        trial = os.environ.get("MAGPIE_TRY_ENGINE")
        sys.path.insert(0, trial or str(engine_dir()))


def tidy_updates(updates: Path | None = None) -> None:
    """Delete engines that are no longer used (at start: a running window may still read the old one)."""
    updates = updates or updates_dir()
    try:
        keep = (updates / "current.txt").read_text(encoding="ascii").strip()
    except OSError:
        keep = ""
    for d in updates.glob("*") if updates.is_dir() else []:
        if d.is_dir() and d.name != keep:
            shutil.rmtree(d, ignore_errors=True)


# --- Update engine -------------------------------------------------------------------------------

def _get(url: str, limit: int = MAX_WHEEL) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "MAGPIE-update-check"})
    with urllib.request.urlopen(req, timeout=60) as r:   # noqa: S310 - https only, see the callers
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError("the download is bigger than expected")
    return data


def pick_wheel(files: list[dict[str, Any]]) -> tuple[str, str]:
    """(url, sha256) of the pure-Python wheel in a list of PyPI files."""
    for f in files:
        url, sha = str(f.get("url") or ""), str((f.get("digests") or {}).get("sha256") or "")
        if f.get("packagetype") == "bdist_wheel" and url.startswith(FILES_HOST) and url.endswith("-none-any.whl") \
                and re.fullmatch(r"[0-9a-f]{64}", sha) and not f.get("yanked"):
            return url, sha
    raise ValueError("PyPI lists no usable file for this version")


def fetch_wheel(files: list[dict[str, Any]], get: Callable[[str], bytes] = _get) -> zipfile.ZipFile:
    url, sha = pick_wheel(files)
    data = get(url)
    if hashlib.sha256(data).hexdigest() != sha:
        raise ValueError("the downloaded file doesn't match PyPI's checksum, so it wasn't used")
    return zipfile.ZipFile(io.BytesIO(data))


def ejs_version(wheel: zipfile.ZipFile) -> str:
    """The yt-dlp-ejs version this yt-dlp asks for."""
    name = next(n for n in wheel.namelist() if n.endswith(".dist-info/METADATA"))
    m = re.search(r"^Requires-Dist: yt-dlp-ejs==([\w.]+)", wheel.read(name).decode("utf-8", "replace"), re.M)
    if not m:
        raise ValueError("this yt-dlp doesn't say which challenge solver it needs")
    return m.group(1)


def unpack(wheel: zipfile.ZipFile, to: Path) -> None:
    root = to.resolve()
    for n in wheel.namelist():
        if not n.startswith("yt_dlp") or ".data/" in n:        # only the code and its dist-info, not the man pages
            continue
        if not (root / n).resolve().is_relative_to(root):
            raise ValueError("bad path in the downloaded file")
        wheel.extract(n, root)


def _try_engine(folder: Path) -> str:
    """Load the engine in a fresh process (and compile it, so it starts fast). Returns its version."""
    from .engine.tools import NO_WINDOW
    r = subprocess.run([str(Path(sys.executable).with_name(HELPER)), "try-engine", str(folder)], capture_output=True,
                       text=True, timeout=300, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL,
                       env={**os.environ, "MAGPIE_TRY_ENGINE": str(folder)})
    if r.returncode != 0:
        raise ValueError("the new engine didn't start: " + (r.stderr.strip().splitlines() or ["no details"])[-1])
    return r.stdout.strip()


def install_engine(version: str, pypi: dict[str, Any], updates: Path | None = None,
                   get: Callable[[str], bytes] = _get, attempt: Callable[[Path], str] = _try_engine) -> list[str]:
    """Download, check, unpack and switch to yt-dlp `version`. Returns lines for the details box; raises
    OSError / ValueError (nothing changed then)."""
    updates = updates or updates_dir()
    lines = [f"Downloading yt-dlp {version} from PyPI"]
    ytdlp = fetch_wheel((pypi.get("releases") or {}).get(version) or [], get)
    ejs = ejs_version(ytdlp)
    lines.append(f"Downloading yt-dlp-ejs {ejs} from PyPI")
    solver = fetch_wheel(json.loads(get(f"https://pypi.org/pypi/yt-dlp-ejs/{ejs}/json")).get("urls") or [], get)
    lines.append("Checksums match (SHA-256)")
    folder, tmp = updates / version, updates / f"new-{os.getpid()}"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        tmp.mkdir(parents=True)
        unpack(ytdlp, tmp)
        unpack(solver, tmp)
        if not version_in(tmp):
            raise ValueError("the downloaded engine is incomplete")
        lines.append(f"Tried it: yt-dlp {attempt(tmp)} starts")
        if folder.exists():
            shutil.rmtree(folder)
        tmp.rename(folder)
        note = updates / "current.tmp"
        note.write_text(version, encoding="ascii")
        note.replace(updates / "current.txt")
    except zipfile.BadZipFile as e:
        raise ValueError(str(e)) from e
    except subprocess.SubprocessError as e:
        raise ValueError("the new engine didn't start") from e
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    lines.append("Done")
    return lines
