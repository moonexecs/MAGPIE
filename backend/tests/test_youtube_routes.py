"""
YouTube's bot check (24 Dec 2026): open_url() moves to the next route when YouTube refuses
one, remembers what worked, and leaves real errors and other sites alone. No internet:
yt-dlp's extract_info is replaced by a fake YouTube that refuses chosen routes.
"""
from __future__ import annotations

import json

import pytest
import yt_dlp
from yt_dlp.utils import DownloadError

from magpie import config
from magpie.engine import playlist, ytdl
from magpie.engine.tools import Tools
from magpie.engine.ytdl import EngineError, extract, open_url, youtube_routes
from magpie.preview import PreviewRegistry, open_item

URL = "https://www.youtube.com/watch?v=bcdefghijkl"
BOT = "ERROR: [youtube] bcdefghijkl: Sign in to confirm you\u2019re not a bot. Use --cookies"
NO_V6 = "ERROR: [youtube] x: Unable to download API page: No remote IPv6 addresses available for connect, " \
        "can't use '::' as source address"
TOOLS = Tools(None, None, None)


@pytest.fixture
def youtube(tmp_path, monkeypatch):
    """errors: route -> the message YouTube answers with; tried: the routes used, in order."""
    for name in ("DATA_DIR", "TMP_DIR", "LOG_DIR", "YTDLP_CACHE_DIR"):
        monkeypatch.setattr(config, name, tmp_path)

    class Fake:
        errors: dict[str, str] = {}
        tried: list[str | None] = []
        closed = 0

    fake = Fake()
    fake.errors, fake.tried = {}, []

    def route_of(params):
        if params.get("extractor_args"):
            return "embedded"
        return {"0.0.0.0": "ipv4", "::": "ipv6"}.get(params.get("source_address"))

    def extract_info(self, url, download=True, **kw):
        route = route_of(self.params)
        fake.tried.append(route)
        if route in fake.errors:
            raise DownloadError(fake.errors[route])
        return {"id": "bcdefghijkl", "title": "T", "formats": [], "route": route}

    real_close = yt_dlp.YoutubeDL.close

    def close(self):
        fake.closed += 1
        real_close(self)

    monkeypatch.setattr(yt_dlp.YoutubeDL, "extract_info", extract_info)
    monkeypatch.setattr(yt_dlp.YoutubeDL, "close", close)
    return fake


def test_refused_ipv4_switches_to_ipv6_and_remembers(youtube):
    youtube.errors = {"ipv4": BOT}
    assert extract(URL, TOOLS, {})["route"] == "ipv6"
    assert extract(URL, TOOLS, {})["route"] == "ipv6"
    assert youtube.tried == ["ipv4", "ipv6", "ipv6"]          # the second call went straight there
    youtube.errors = {"ipv6": BOT}                            # and back, when YouTube flips again
    assert extract(URL, TOOLS, {})["route"] == "ipv4"
    assert youtube_routes({})[0] == "ipv4"


def test_working_route_is_not_changed(youtube):
    assert extract(URL, TOOLS, {})["route"] == "ipv4"
    assert youtube.tried == ["ipv4"] and not ytdl._route_file().exists()


@pytest.mark.parametrize("v6", [NO_V6, BOT, "ERROR: [youtube] x: The read operation timed out"])
def test_embedded_player_is_the_last_route(youtube, v6):
    youtube.errors = {"ipv4": BOT, "ipv6": v6}
    assert extract(URL, TOOLS, {})["route"] == "embedded"
    assert youtube.tried == ["ipv4", "ipv6", "embedded"]
    at = json.loads(ytdl._route_file().read_text(encoding="utf-8"))["at"]
    assert youtube_routes({}, now=at + 60)[0] == "embedded"
    assert youtube_routes({}, now=at + ytdl.EMBEDDED_FOR + 1)[0] == "ipv4"      # only a stopgap


@pytest.mark.parametrize("last", [BOT, "ERROR: [youtube] x: Playback on other websites has been disabled"])
def test_refused_everywhere_reports_the_bot_check(youtube, last):
    youtube.errors = {"ipv4": BOT, "ipv6": NO_V6, "embedded": last}
    with pytest.raises(EngineError) as e:
        extract(URL, TOOLS, {})
    assert e.value.err.code == "login" and "bot" in e.value.err.message
    assert youtube.closed == 3 and not ytdl._route_file().exists()


@pytest.mark.parametrize("message,code", [("ERROR: [youtube] x: Private video. Sign in", "private"),
                                          ("ERROR: [youtube] x: getaddrinfo failed", "network")])
def test_real_errors_are_not_retried(youtube, message, code):
    youtube.errors = {"ipv4": message}
    with pytest.raises(EngineError) as e:
        extract(URL, TOOLS, {})
    assert e.value.err.code == code and youtube.tried == ["ipv4"]


def test_other_sites_have_one_route(youtube):
    youtube.errors = {None: BOT}
    with pytest.raises(DownloadError):
        open_url({}, "https://www.twitch.tv/videos/1", {}, download=False)
    assert youtube.tried == [None]


def test_setting_picks_the_first_route_and_resets_the_memory(youtube):
    youtube.errors = {"ipv4": BOT}
    extract(URL, TOOLS, {})
    assert youtube_routes({})[0] == "ipv6"
    assert youtube_routes({"youtube_ipv4": False}) == ["ipv6", "ipv4", "embedded"]
    ytdl._route_file().write_text("{broken", encoding="utf-8")
    assert youtube_routes({}) == ["ipv4", "ipv6", "embedded"]


def test_preview_and_pasted_lists_switch_too(youtube):
    youtube.errors = {"ipv4": BOT}
    item, _ = open_item(PreviewRegistry(), URL, TOOLS, {})
    assert item.ydl.params["source_address"] == "::"          # the proxy reads streams the same way
    ytdl._route_file().unlink()
    row, ydl = playlist.resolve_link(URL, TOOLS, {})
    assert ydl.params["source_address"] == "::" and row["title"] == "T"
