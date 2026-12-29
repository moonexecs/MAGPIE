"""Typed names, GIF speed and crop, web pictures, SoundCloud, the old folder."""

import pytest

from magpie import config, webdrop
from magpie.engine import convert, paths, platforms


def test_typed_name():
    assert paths.typed_name("My clip.mp4") == "My clip"
    assert paths.typed_name("  ") is None
    fields = {"title": "x", "ext": "mp4"}
    assert paths.render_filename(paths.literal_template("a {title} b"), fields) == "a {title} b.mp4"


def test_gif_options():
    o = convert.clean_options("gif", {"speed": 2, "width": 500, "crop": {"x": 0.25, "y": 0, "w": 0.5, "h": 1}})
    assert (o["speed"], o["width"], o["crop"]["w"]) == (2, 500, 0.5)
    for bad in ({"speed": 50}, {"width": 3}, {"crop": {"x": 0.9, "y": 0, "w": 0.5, "h": 1}}):
        with pytest.raises(ValueError):
            convert.clean_options("gif", bad)


def test_web_picture(tmp_path, monkeypatch):
    monkeypatch.setattr(webdrop, "folder", lambda: tmp_path)
    p = webdrop.store(b"\x89PNG\r\n\x1a\n" + b"\0" * 40, "..\\..\\evil.exe")
    assert p.parent.parent == tmp_path and p.suffix == ".png"
    with pytest.raises(webdrop.DropError):
        webdrop.store(b"MZ not a picture", "a.png")


def test_soundcloud_and_spotify():
    assert platforms.is_supported("https://soundcloud.com/artist/song")
    assert not platforms.playlist_kind("https://soundcloud.com/artist/song").is_playlist
    assert platforms.playlist_kind("https://soundcloud.com/artist/sets/album").is_playlist
    assert not platforms.is_supported("https://open.spotify.com/track/1")
    assert "Spotify" in platforms.refusal("https://open.spotify.com/track/1")
    assert "Spotify" not in platforms.refusal("https://notspotify.com/x")


def test_old_folder_moves_once():
    old = str(config.default_download_dir().with_name("LocalClip"))
    s = {"download_dir": old, "platform_dirs": {"x": r"D:\Mine\LocalClip"}, "trimmer": {"dest": old}}
    config._leave_localclip(s)
    assert s["download_dir"] == s["trimmer"]["dest"] == str(config.default_download_dir())
    assert s["platform_dirs"]["x"] == r"D:\Mine\LocalClip"          # a folder of their own stays


# --- "MAGPIE x is available" -------------------------------------------------------------------------

def test_app_update_banner(monkeypatch):
    from magpie import app_update
    settings, events = {}, []
    u = app_update.AppUpdate(settings, lambda: None, events.append)
    monkeypatch.setattr(app_update, "REPO", "")
    assert u.state() is None and not u.due()                       # no address: never asks
    monkeypatch.setattr(app_update, "REPO", "someone/magpie")
    monkeypatch.setattr(app_update, "__version__", "1.9.0")
    assert u.due() and u.state()["latest"] is None
    for tag, shown in (("v1.10.0", "1.10.0"), ("1.9", None), ("v1.8.5", None), ("nightly", None), ("v2<b>", None)):
        monkeypatch.setattr(app_update, "fetch_latest", lambda: {"tag_name": tag, "html_url": "https://evil.test/"})
        u.check()
        assert events[-1]["app_update"]["latest"] == shown, tag
    assert not u.due() and app_update.page() == "https://github.com/someone/magpie/releases/latest"
    settings.update(app_latest="1.10.0", last_app_check=0)

    def offline():
        raise OSError("no network")
    monkeypatch.setattr(app_update, "fetch_latest", offline)
    u.check()                                                      # quiet, asks again next start
    assert u.state()["latest"] == "1.10.0" and u.due()
    monkeypatch.setattr(app_update, "__version__", "1.10.0")
    assert u.state()["latest"] is None                             # installed: the banner is gone
    settings["app_update_check"] = False
    assert not u.due()
