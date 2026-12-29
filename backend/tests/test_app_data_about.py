"""
Customer-ready pass (no paywall: the user chose to keep MAGPIE fully open).

  - app data in %LOCALAPPDATA%\\MAGPIE (MAGPIE_DATA_DIR overrides), and the one-time copy of
    the old <project>\\data folder (settings, history via SQLite backup, archive)
  - Videos\\MAGPIE as the suggested download folder
  - the About page (/api/about, /api/about/open with only known links) and
    THIRD-PARTY-NOTICES.txt kept in step with about.py
  - the first-run welcome: new users see it, people who already had settings skip it
  - error texts: a crash inside a route is said in plain words, never a stack trace
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_ripper_server import api, server, session  # noqa: F401  (fixtures)

from magpie import __version__, about, config, desktop
from magpie.history import History


# --- data folder -----------------------------------------------------------------------------------

def test_data_dir_from_env():
    assert config.data_dir_from_env({"MAGPIE_DATA_DIR": r"D:\x"}) == Path(r"D:\x")
    assert config.data_dir_from_env({"LOCALAPPDATA": r"C:\Users\u\AppData\Local"}) == Path(r"C:\Users\u\AppData\Local\MAGPIE")
    assert config.data_dir_from_env({}) == config.LEGACY_DATA_DIR


def test_tests_never_use_the_real_data_folder():
    # conftest.py sets MAGPIE_DATA_DIR before magpie is imported
    assert "test-output" in str(config.DATA_DIR)


def test_default_download_folder_is_magpie():
    assert config.default_download_dir().parts[-2:] == ("Videos", "MAGPIE")


def _legacy(tmp_path: Path) -> Path:
    old = tmp_path / "old"
    old.mkdir()
    (old / "settings.json").write_text(json.dumps({"purpose": "audio", "download_dir": r"D:\Clips"}), encoding="utf-8")
    (old / "archive.txt").write_text("youtube abc\n", encoding="utf-8")
    (old / "logs").mkdir()
    (old / "logs" / "magpie.log").write_text("old log", encoding="utf-8")
    h = History(old / "history.db")          # WAL mode, like the real one
    h.record_job(SimpleNamespace(id="j1", status="done", batch=None, batch_item=None, error=None,
                                 request={"url": "https://x.test/v", "preset": "h264"}, title="Kept title",
                                 platform="youtube", created=1.0, finished=2.0, path=r"D:\Clips\a.mp4",
                                 size=10, method="one-pass", warnings=[]))
    return old


def test_migration_copies_settings_history_archive(tmp_path):
    old = _legacy(tmp_path)
    new = tmp_path / "new"
    copied = config.migrate_legacy_data(old, new)
    assert sorted(copied) == ["archive.txt", "history.db", "settings.json"]
    assert json.loads((new / "settings.json").read_text(encoding="utf-8"))["purpose"] == "audio"
    assert (new / "archive.txt").read_text(encoding="utf-8") == "youtube abc\n"
    assert not (new / "logs").exists()                       # logs/temp/cache rebuild themselves
    con = sqlite3.connect(new / "history.db")
    try:
        titles = [r[0] for r in con.execute("SELECT title FROM downloads")]
    finally:
        con.close()
    assert titles == ["Kept title"]
    # the old folder stays as a backup, with a note saying where things went
    assert (old / "settings.json").exists() and (old / "history.db").exists()
    assert str(new) in (old / "MOVED.txt").read_text(encoding="utf-8")


def test_migration_runs_once_and_never_overwrites(tmp_path):
    old = _legacy(tmp_path)
    new = tmp_path / "new"
    new.mkdir()
    (new / "settings.json").write_text("{}", encoding="utf-8")
    assert config.migrate_legacy_data(old, new) == []
    assert (new / "settings.json").read_text(encoding="utf-8") == "{}"
    assert not (new / "history.db").exists()


def test_migration_nothing_to_do(tmp_path):
    assert config.migrate_legacy_data(tmp_path / "missing", tmp_path / "new") == []
    same = tmp_path / "same"
    same.mkdir()
    assert config.migrate_legacy_data(same, same) == []


# --- welcome ---------------------------------------------------------------------------------------

def _load_with(tmp_path, monkeypatch, stored):
    tmp_path.mkdir(parents=True, exist_ok=True)
    f = tmp_path / "settings.json"
    if stored is not None:
        f.write_text(json.dumps(stored), encoding="utf-8")
    monkeypatch.setattr(config, "SETTINGS_FILE", f)
    for name in ("DATA_DIR", "TMP_DIR", "LOG_DIR", "YTDLP_CACHE_DIR"):
        monkeypatch.setattr(config, name, tmp_path / name.lower())
    return config.load_settings()


def test_welcome_for_new_users_only(tmp_path, monkeypatch):
    assert _load_with(tmp_path / "a", monkeypatch, None)["welcome_done"] is False
    assert _load_with(tmp_path / "b", monkeypatch, {"purpose": "watch"})["welcome_done"] is True
    assert _load_with(tmp_path / "c", monkeypatch, {"welcome_done": False})["welcome_done"] is False


def test_welcome_setting_is_validated(server, session):  # noqa: F811
    assert api(server, session, "/api/settings", {"welcome_done": True})[0] == 200
    assert server["ctx"].settings["welcome_done"] is True
    assert api(server, session, "/api/settings", {"welcome_done": "yes"})[0] == 400


# --- About -----------------------------------------------------------------------------------------

def test_about_route(server, session):  # noqa: F811
    status, r = api(server, session, "/api/about")
    assert status == 200
    assert r["version"] == __version__ == r["releases"][0]["version"]
    names = {n["name"]: n for n in r["notices"]}
    for must in ("yt-dlp", "FFmpeg + ffprobe", "Deno", "Starlette", "pywebview", "React", "hls.js"):
        assert must in names
    assert names["yt-dlp"]["version"]                        # read from the installed package
    assert names["React"]["version"] == json.loads(about.PACKAGE_JSON.read_text(encoding="utf-8"))["dependencies"]["react"]
    assert "GPL" in names["FFmpeg + ffprobe"]["license"]
    assert r["data_dir"]


def test_every_runtime_package_has_a_notice():
    """A new locked dependency must get a line in about.py (and THIRD-PARTY-NOTICES.txt)."""
    req = (config.ROOT / "requirements.txt").read_text(encoding="utf-8")
    locked = {line.split("==")[0].strip().lower().replace("_", "-")
              for line in req.splitlines() if "==" in line and not line.startswith(("#", " "))}
    listed = {n["package"].lower().replace("_", "-") for n in about.NOTICES if n.get("package")}
    assert locked - listed == set(), f"missing from about.NOTICES: {locked - listed}"
    npm = json.loads(about.PACKAGE_JSON.read_text(encoding="utf-8"))["dependencies"]
    assert set(npm) <= {n["npm"] for n in about.NOTICES if n.get("npm")}


def test_notices_file_matches_about_py():
    on_disk = about.NOTICES_FILE.read_text(encoding="utf-8").replace("\r\n", "\n")
    assert on_disk == about.notices_text(), "run: .venv\\Scripts\\python.exe scripts\\write_notices.py"


def test_about_open_only_known_things(server, session, monkeypatch):  # noqa: F811
    opened = []
    monkeypatch.setattr(desktop, "open_file", lambda p: opened.append(("file", str(p))))
    monkeypatch.setattr(desktop, "open_url", lambda u: opened.append(("url", u)))
    assert api(server, session, "/api/about/open", {"what": "data"})[0] == 200
    assert api(server, session, "/api/about/open", {"what": "notices"})[0] == 200
    assert api(server, session, "/api/about/open", {"what": "url", "url": "https://ffmpeg.org"})[0] == 200
    assert api(server, session, "/api/about/open", {"what": "issues"})[0] == 200
    assert api(server, session, "/api/about/open", {"what": "release"})[0] == 200
    assert api(server, session, "/api/about/open", {"what": "channel"})[0] == 200
    assert opened == [("file", str(config.DATA_DIR)), ("file", str(about.NOTICES_FILE)), ("url", "https://ffmpeg.org"),
                      ("url", "https://github.com/moonexecs/MAGPIE/issues"), ("url", "https://github.com/moonexecs/MAGPIE/releases/latest"),
                      ("url", "https://www.youtube.com/@moonexe")]
    for bad in ({"what": "url", "url": "https://evil.example"}, {"what": "url", "url": "file:///C:/Windows"},
                {"what": "url"}, {"what": "path", "path": "C:\\Windows"}, {}):
        status, r = api(server, session, "/api/about/open", bad)
        assert status == 400, bad
    assert len(opened) == 6


def test_open_url_refuses_non_https():
    with pytest.raises(ValueError):
        desktop.open_url("file:///C:/Windows/notepad.exe")


def test_release_notes_shape():
    versions = [r["version"] for r in about.RELEASES]
    assert versions[0] == __version__
    assert len(set(versions)) == len(versions)
    assert all(r["notes"] and r["title"] for r in about.RELEASES)


# --- errors ----------------------------------------------------------------------------------------

def test_unexpected_error_is_plain(server, session, monkeypatch):  # noqa: F811
    def boom():
        raise RuntimeError("Traceback (most recent call last): secret internals")
    monkeypatch.setattr(about, "info", boom)
    status, r = api(server, session, "/api/about")
    assert status == 500
    msg = r["error"]["message"]
    assert "Traceback" not in msg and "secret" not in msg
    assert "debug log" in msg


def test_portable_version_keeps_its_data_next_to_it(tmp_path, monkeypatch):
    exe = tmp_path / "MAGPIE.exe"
    assert config.portable_dir(exe) is None
    (tmp_path / "portable.txt").write_text("x")
    monkeypatch.setattr(config, "_portable", config.portable_dir(exe))
    assert config.data_dir_from_env({"LOCALAPPDATA": r"C:\L"}) == tmp_path / "data"
    assert config.data_dir_from_env({"MAGPIE_DATA_DIR": r"D:\x"}) == Path(r"D:\x")
