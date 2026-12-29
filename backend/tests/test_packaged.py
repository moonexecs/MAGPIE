"""The installed program (packaged.py): which engine is used, and Update engine without pip."""
from __future__ import annotations

import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path

import pytest

from magpie import packaged, updater

HOST = packaged.FILES_HOST


def wheel(**files: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


def ytdlp(version: str, ejs: str = "0.9.0", **extra: str) -> bytes:
    return wheel(**{"yt_dlp/__init__.py": "", f"yt_dlp-{version}.dist-info/METADATA":
                    f"Name: yt-dlp\nVersion: {version}\nRequires-Dist: yt-dlp-ejs=={ejs}; extra == 'default'\n",
                    f"yt_dlp-{version}.data/data/share/man/yt-dlp.1": "man", **extra})


EJS = wheel(**{"yt_dlp_ejs/__init__.py": "", "yt_dlp_ejs-0.9.0.dist-info/METADATA": "Name: yt-dlp-ejs\nVersion: 0.9.0\n"})


def entry(data: bytes, name: str, **kw) -> dict:
    return {"packagetype": "bdist_wheel", "url": f"{HOST}{name}-py3-none-any.whl",
            "digests": {"sha256": hashlib.sha256(data).hexdigest()}, **kw}


def pypi(version: str, data: bytes, solver: bytes = EJS):
    """(PyPI's answer for yt-dlp, a fake download function)"""
    pages = {f"{HOST}yt-py3-none-any.whl": data, f"{HOST}ejs-py3-none-any.whl": solver,
             "https://pypi.org/pypi/yt-dlp-ejs/0.9.0/json": json.dumps({"urls": [entry(EJS, "ejs")]}).encode()}
    return {"releases": {version: [entry(data, "yt")]}}, pages.__getitem__


def make_engine(folder: Path, version: str) -> Path:
    with zipfile.ZipFile(io.BytesIO(ytdlp(version))) as a, zipfile.ZipFile(io.BytesIO(EJS)) as b:
        packaged.unpack(a, folder)
        packaged.unpack(b, folder)
    return folder


def test_install_switches_and_tidies(tmp_path):
    up, bundled = tmp_path / "engine", make_engine(tmp_path / "bundled", "2026.12.12")
    assert packaged.engine_dir(bundled, up) == bundled                      # nothing installed yet
    for v in ("2026.12.20", "2026.12.21"):
        listing, get = pypi(v, ytdlp(v))
        packaged.install_engine(v, listing, up, get, attempt=packaged.version_in)
        assert packaged.engine_dir(bundled, up) == up / v
    assert not list(up.glob("*/yt_dlp-*.data"))                             # man pages stay out
    packaged.tidy_updates(up)
    assert sorted(p.name for p in up.iterdir()) == ["2026.12.21", "current.txt"]
    # a newer MAGPIE that comes with a newer engine wins over the old update
    assert packaged.engine_dir(newer := make_engine(tmp_path / "newer", "2027.01.05"), up) == newer


def test_bad_downloads_change_nothing(tmp_path):
    up, v = tmp_path / "engine", "2026.12.20"
    good = ytdlp(v)
    listing, get = pypi(v, good)
    cases = [
        (listing, lambda url: get(url) + b"x" if url.endswith(".whl") else get(url), packaged.version_in),   # changed on the way
        ({"releases": {v: [entry(good, "yt", url="https://evil.example/yt-py3-none-any.whl")]}}, get, packaged.version_in),
        ({"releases": {v: [entry(good, "yt", yanked=True)]}}, get, packaged.version_in),
        ({"releases": {}}, get, packaged.version_in),
        (*pypi(v, wheel(**{"yt_dlp/__init__.py": "", "yt_dlp-1.dist-info/METADATA": "Version: 1\n"})), packaged.version_in),  # no solver
        (*pypi(v, ytdlp(v, **{"yt_dlp/../../../evil.py": "x"})), packaged.version_in),
    ]

    def broken(folder):
        raise ValueError("the new engine didn't start")
    cases.append((listing, get, broken))
    for listing_, get_, attempt in cases:
        with pytest.raises(ValueError):
            packaged.install_engine(v, listing_, up, get_, attempt)
        assert not up.exists() or not list(up.iterdir())
    assert not list(tmp_path.rglob("evil.py"))


def test_engine_dir_ignores_a_broken_note(tmp_path):
    bundled = make_engine(tmp_path / "b", "2026.12.12")
    up = tmp_path / "engine"
    up.mkdir()
    make_engine(tmp_path / "outside", "2027.01.01")
    for note in ("", "nope", "../outside", "..\\outside"):
        (up / "current.txt").write_text(note, encoding="ascii")
        assert packaged.engine_dir(bundled, up) == bundled


def test_updater_uses_it_when_packaged(monkeypatch):
    seen = []
    versions = iter(["2026.12.12", "2026.12.20"])
    monkeypatch.setattr(packaged, "FROZEN", True)
    monkeypatch.setattr(packaged, "install_engine", lambda v, listing: seen.append(v) or ["ok"])
    data = {"releases": {"2026.12.20": [{"yanked": False}]}, "info": {}}
    u = updater.Updater({}, lambda: None, lambda ev: None, fetch=lambda: data, version_of=lambda: next(versions))
    u._run()
    assert (u.status, u.old, u.new, seen) == ("done", "2026.12.12", "2026.12.20", ["2026.12.20"])


def test_child_command(monkeypatch):
    assert packaged.child_command("magpie.worker")[1:] == ["-m", "magpie.worker"]
    monkeypatch.setattr(packaged, "FROZEN", True)
    monkeypatch.setattr(sys, "executable", r"C:\Apps\MAGPIE\MAGPIE.exe")
    assert packaged.child_command("magpie.ripper.deep") == [r"C:\Apps\MAGPIE\magpie-helper.exe", "deep"]


@pytest.mark.skipif(sys.platform != "win32", reason="the mark is an NTFS thing")
def test_unblock_takes_the_download_mark_off(tmp_path):
    lib = tmp_path / "pythonnet" / "runtime" / "Python.Runtime.dll"
    files = [lib, tmp_path / "webview" / "lib" / "WebView2Loader.dll", tmp_path / "tools" / "ffmpeg.exe"]
    for f in files:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"MZ")
        Path(f"{f}:Zone.Identifier").write_text("[ZoneTransfer]\nZoneId=3\n")
    assert packaged.unblock(tmp_path) == 3
    for f in files:
        assert f.read_bytes() == b"MZ"
        with pytest.raises(OSError):
            open(f"{f}:Zone.Identifier")
    assert packaged.unblock(tmp_path) == 0
