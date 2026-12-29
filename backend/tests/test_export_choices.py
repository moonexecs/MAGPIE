"""
Export choices redesign.

  * Downloader purposes: Watch · Discord ready · Audio only · Custom export… (Resolve + Original)
  * old settings migrate once (purpose "resolve" -> Watch, its choice kept in Custom export)
  * Trimmer presets regrouped into cards (Audio only gains M4A)
  * Discord ready in the Downloader: the part is fetched (near-lossless, or a stream copy for a
    whole video), then fitted by the Trimmer's own engine (trim_run.run_output) -- checked here
    with a REAL download from a local fake site and real ffmpeg
  * /api/fit-estimate, size targets on jobs and batches (with per-item overrides)
"""
from __future__ import annotations

import json
from dataclasses import asdict

import pytest

from magpie import config
from magpie.engine import presets as P
from magpie.engine import trim_local as T
from magpie.engine.ffmpeg import probe
from magpie.engine.sections import ClipRequest, download_clip
from magpie.engine.ytdl import EngineError
from test_fallback import TOOLS, clip, isolated, needs_ffmpeg, site  # noqa: F401  (fixtures)
from test_server import _item, _wait, req, server, session  # noqa: F401  (fixtures)


# --- settings migration ----------------------------------------------------------------------


def _load(tmp_path, monkeypatch, stored):
    for name, sub in (("DATA_DIR", ""), ("TMP_DIR", "tmp"), ("LOG_DIR", "logs"), ("YTDLP_CACHE_DIR", "cache")):
        monkeypatch.setattr(config, name, tmp_path / sub if sub else tmp_path)
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")
    (tmp_path / "settings.json").write_text(json.dumps(stored), encoding="utf-8")
    return config.load_settings()


def test_resolve_purpose_becomes_watch_and_keeps_the_custom_choice(tmp_path, monkeypatch):
    s = _load(tmp_path, monkeypatch, {"purpose": "resolve", "resolve_preset": "dnxhr_sq", "resolve_quality": "720",
                                      "video_preset": "h264", "quality": "1080"})
    assert s["purpose"] == "watch" and s["quality"] == "1080"
    assert s["custom_preset"] == "dnxhr_sq" and s["custom_quality"] == "720"
    config.save_settings(s)
    saved = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert not {"video_preset", "resolve_preset", "resolve_quality"} & set(saved)      # old keys dropped


def test_watch_original_moves_into_custom_export(tmp_path, monkeypatch):
    s = _load(tmp_path, monkeypatch, {"purpose": "watch", "video_preset": "original", "quality": "best"})
    assert s["purpose"] == "custom" and s["custom_preset"] == "original" and s["custom_quality"] == "best"


def test_the_users_own_settings_migrate_cleanly(tmp_path, monkeypatch):
    """A settings file from before the export choices redesign (Watch 1080p, MP3, Trimmer on Discord ready)."""
    s = _load(tmp_path, monkeypatch, {
        "purpose": "watch", "video_preset": "h264", "resolve_preset": "h264_pcm", "audio_preset": "mp3",
        "quality": "1080", "resolve_quality": "1080", "trim_mode": "precise",
        "trimmer": {"preset": "fit", "more": "h264", "size_mb": 10, "hq_gpu": False, "join": False,
                    "dest_mode": "next", "dest": None}})
    assert (s["purpose"], s["quality"], s["audio_preset"]) == ("watch", "1080", "mp3")
    assert (s["custom_preset"], s["custom_quality"], s["discord_mb"]) == ("h264_pcm", "1080", 10)
    assert s["trimmer"]["preset"] == "fit" and s["trimmer"]["more"] == "h264"      # still a Custom export format
    assert s["trimmer"]["fast"] == "fast_1080" and s["trimmer"]["audio"] == "mp3"


def test_trimmer_audio_formats_move_to_the_audio_card(tmp_path, monkeypatch):
    s = _load(tmp_path, monkeypatch, {"trimmer": {"preset": "fast_720", "more": "wav", "size_mb": 25}})
    t = s["trimmer"]
    assert t["audio"] == "wav" and t["more"] == "h264_pcm" and t["fast"] == "fast_720" and t["size_mb"] == 25


def test_migration_runs_once(tmp_path, monkeypatch):
    """A new file is left alone (e.g. the user later picked Watch with Custom = Original)."""
    s = _load(tmp_path, monkeypatch, {"purpose": "custom", "custom_preset": "dnxhr_hq", "custom_quality": "best",
                                      "resolve_preset": "h264_pcm",
                                      "trimmer": {**config.DEFAULT_SETTINGS["trimmer"], "audio": "m4a"}})
    assert (s["purpose"], s["custom_preset"], s["custom_quality"]) == ("custom", "dnxhr_hq", "best")
    assert s["trimmer"]["audio"] == "m4a"


# --- presets ---------------------------------------------------------------------------------


def test_intermediate_is_near_lossless_and_keeps_the_timing():
    pr = P.PRESETS["intermediate"]
    assert pr.hidden and "intermediate" not in P.PUBLIC
    args = P.encode_args(pr, False, True, True)
    assert "passthrough" in args and "cfr" not in args                    # VFR stays VFR
    assert args[args.index("-crf:v:0") + 1] == "12" and "flac" in args and args[-2:] == ["-f", "matroska"]
    gpu = P.encode_args(pr, True, True, True)
    assert "h264_nvenc" in gpu and gpu[gpu.index("-qp:v:0") + 1] == "14"
    with pytest.raises(ValueError):
        P.encode_args(P.PRESETS["fit"], False, True, True)                 # fitted by trim_local, never one-pass


def test_trimmer_m4a_and_cards():
    assert T.TRIM_CARDS == ("discord", "fast", "hq", "audio", "original", "custom")
    assert {p.group for p in T.TRIM_PRESETS.values()} == set(T.TRIM_CARDS)
    info = {"kind": "video", "duration": 10.0, "ext": "mp4",
            "video": {"index": 0, "width": 1280, "height": 720, "fps": 30.0},
            "audio": [{"index": 1, "channels": 2}, {"index": 2, "channels": 2, "title": "Mic"}]}
    plan = T.plan_trim(info, [(1, 4)], "m4a", {"audio": "auto"})
    assert plan.ok and plan.outputs[0].ext == "m4a" and plan.audio["mode"] == "mix"      # tracks mixed
    assert "ipod" in plan.outputs[0].args and "-vn" in plan.outputs[0].args


# --- Discord ready, for real -----------------------------------------------------------------


@needs_ffmpeg
def test_discord_ready_section_is_fetched_then_fitted(site, isolated):
    site.refuse_first = 0
    url = f"http://127.0.0.1:{site.server_port}/clip.mp4"
    dest = isolated["tmp"] / "out"
    r = download_clip(ClipRequest(url, preset="fit", start=0.5, end=3.5, size_mb=1, dest=str(dest)), TOOLS,
                      isolated["settings"])
    assert r.method == "one-pass+fit"
    assert r.path.suffix == ".mp4" and r.path.parent == dest
    size = r.path.stat().st_size
    assert 0 < size <= 1_000_000
    info = probe(TOOLS.ffprobe, r.path)
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    a = next(s for s in info["streams"] if s["codec_type"] == "audio")
    assert v["codec_name"] == "h264" and a["codec_name"] == "aac" and int(a["sample_rate"]) == 48000
    assert abs(float(info["format"]["duration"]) - 3.0) < 0.15
    assert info["format"]["tags"].get("title") == "Fake clip"               # tags carried
    assert not list((isolated["tmp"] / "tmp").glob("job*"))


@needs_ffmpeg
def test_discord_ready_whole_video_is_a_plain_download_then_fitted(site, isolated):
    site.refuse_first = 0
    url = f"http://127.0.0.1:{site.server_port}/clip.mp4"
    r = download_clip(ClipRequest(url, preset="fit", size_mb=2, dest=str(isolated["tmp"] / "w")), TOOLS,
                      isolated["settings"])
    assert r.method == "full+fit" and r.path.stat().st_size <= 2_000_000
    assert abs(float(probe(TOOLS.ffprobe, r.path)["format"]["duration"]) - 4.0) < 0.15


@needs_ffmpeg
def test_discord_ready_refuses_before_fetching_when_it_cannot_fit(site, isolated):
    site.refuse_first = 0
    isolated["state"]["duration"] = 3 * 3600
    url = f"http://127.0.0.1:{site.server_port}/clip.mp4"
    with pytest.raises(EngineError) as e:
        download_clip(ClipRequest(url, preset="fit", start=0, end=2 * 3600, size_mb=1,
                                  dest=str(isolated["tmp"] / "x")), TOOLS, isolated["settings"])
    assert e.value.err.code == "fit" and "Cut it to about" in e.value.err.message
    assert site.requests == 0                                              # nothing was fetched


def test_hidden_preset_is_refused_by_the_engine():
    with pytest.raises(EngineError):
        download_clip(ClipRequest("https://example.com/v", preset="intermediate"), TOOLS, {})


@needs_ffmpeg
def test_shared_runner_retries_once_when_over(tmp_path):
    """trim_run.run_output (Trimmer jobs and Discord ready): over the limit -> once more at 90 %."""
    import subprocess
    from magpie.engine import tools as toolmod
    from magpie.engine.convert import probe as cprobe
    from magpie.engine.trim_run import OutputError, run_output
    src = tmp_path / "busy.mp4"
    subprocess.run([TOOLS.ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=640x360:rate=30:duration=4,noise=alls=40:allf=t", "-c:v", "libx264", "-crf", "10",
                    "-pix_fmt", "yuv420p", str(src)], check=True, creationflags=toolmod.NO_WINDOW)
    plan = T.plan_trim(cprobe(TOOLS.ffprobe, src), [(None, None)], "fit", {"size_mb": 1})
    o = asdict(plan.outputs[0])
    o["limit_bytes"] = 1                                   # impossible: forces the retry, then the error
    with pytest.raises(OutputError) as e:
        run_output(o, src, tmp_path / "out.mp4", tmp_path, TOOLS.ffmpeg, None, None)
    assert "second try" in e.value.message


# --- server ----------------------------------------------------------------------------------


def _api(server, session, path, body=None, method="POST"):
    status, _, raw = req(server, method, path, body, headers=session["api"])
    return status, json.loads(raw or b"{}")


def _video_item(server, item_id):
    item = _item(server, item_id)
    item.info.update({"duration": 600, "formats": [
        {"format_id": "1080", "vcodec": "avc1", "acodec": "none", "width": 1920, "height": 1080, "fps": 60, "tbr": 8000},
        {"format_id": "a", "vcodec": "none", "acodec": "mp4a"}]})
    return item


def test_fit_estimate(server, session):
    _video_item(server, "fitest")
    st, r = _api(server, session, "/api/fit-estimate", {"item_id": "fitest", "size_mb": 10, "lengths": [30, 600]})
    assert st == 200, r
    ok, bad = r["fits"]
    assert ok["ok"] and ok["limit_bytes"] == 10_000_000 and "720p60" in ok["label"]   # a 30 s clip
    assert not bad["ok"] and "Cut it to about" in bad["error"] and bad["max_seconds"] < 600
    assert _api(server, session, "/api/fit-estimate", {"item_id": "nope", "size_mb": 10, "lengths": [5]})[0] == 404
    for body in ({"size_mb": 0, "lengths": [5]}, {"size_mb": "10", "lengths": [5]}, {"size_mb": 10, "lengths": []},
                 {"size_mb": 10, "lengths": [-1]}, {"size_mb": 10, "lengths": "5"}):
        assert _api(server, session, "/api/fit-estimate", {"item_id": "fitest", **body})[0] == 400, body


def test_jobs_carry_the_size_target(server, session, tmp_path):
    _video_item(server, "fitjob")
    st, r = _api(server, session, "/api/jobs", {"item_id": "fitjob", "preset": "fit", "size_mb": 25, "dest": str(tmp_path),
                                               "segments": [{"start": 1, "end": 5}, {"start": 8, "end": 9}]})
    assert st == 200, r
    reqs = [server["ctx"].jobs.get(j["id"]).request for j in r["jobs"]]
    assert all(q["preset"] == "fit" and q["size_mb"] == 25 for q in reqs)
    st, r = _api(server, session, "/api/jobs", {"item_id": "fitjob", "preset": "h264", "dest": str(tmp_path),
                                               "segments": [{"start": 1, "end": 2}]})
    assert "size_mb" not in server["ctx"].jobs.get(r["jobs"][0]["id"]).request
    for bad in ({"preset": "intermediate"}, {"preset": "fit", "size_mb": 0}, {"preset": "fit", "size_mb": True},
                {"preset": "fit", "size_mb": 99999}):
        body = {"item_id": "fitjob", "dest": str(tmp_path), "segments": [{"start": 1, "end": 2}], **bad}
        assert _api(server, session, "/api/jobs", body)[0] == 400, bad
    assert _api(server, session, "/api/filename", {"item_id": "fitjob", "preset": "intermediate"})[0] == 400


def test_batch_size_with_per_item_override(server, session, tmp_path):
    assert _api(server, session, "/api/settings", {"batch_delay_seconds": 0})[0] == 200
    items = [{"url": "https://www.twitch.tv/videos/11", "index": 1, "title": "a"},
             {"url": "https://www.twitch.tv/videos/12", "index": 2, "title": "b", "size_mb": 50},
             {"url": "https://www.twitch.tv/videos/13", "index": 3, "title": "c", "preset": "mp3"}]
    body = {"kind": "multi", "title": "Fit batch", "items": items,
            "options": {"preset": "fit", "quality": "best", "size_mb": 10, "dest": str(tmp_path)}}
    st, r = _api(server, session, "/api/batches", body)
    assert st == 200, r
    b = server["ctx"].batches.get(r["batch"]["id"])
    got = {it.index: it.request for it in b.items}
    assert got[1]["size_mb"] == 10 and got[2]["size_mb"] == 50
    assert got[3]["preset"] == "mp3" and "size_mb" not in got[3]
    assert b.options["size_mb"] == 10
    server["ctx"].batches.cancel(b.id)
    bad = {**body, "items": [{**items[0], "size_mb": -3}]}
    assert _api(server, session, "/api/batches", bad)[0] == 400
    assert _api(server, session, "/api/batches", {**body, "options": {**body["options"], "preset": "intermediate"}})[0] == 400


def test_new_settings_are_validated(server, session):
    for good in ({"discord_mb": 25}, {"discord_mb": 7.5}, {"custom_preset": "original"}, {"custom_quality": "best"},
                 {"purpose": "discord"}):
        assert _api(server, session, "/api/settings", good)[0] == 200, good
    for bad in ({"discord_mb": 0}, {"discord_mb": "10"}, {"custom_preset": "fit"}, {"custom_preset": "mp3"},
                {"purpose": "resolve"}, {"video_preset": "h264"}, {"resolve_quality": "1080"}):
        assert _api(server, session, "/api/settings", bad)[0] == 400, bad
    st, r = _api(server, session, "/api/state", method="GET")
    assert r["settings"]["purpose"] == "discord" and r["settings"]["discord_mb"] == 7.5
    assert "discord_mb" in __import__("magpie.diagnostics", fromlist=["x"]).SAFE_SETTINGS


def test_fit_estimate_counts_an_unknown_frame_rate_as_60(server, session):
    """Twitch clips report no fps; the real Discord-ready file came out 1080p60, so the estimate must say so."""
    item = _video_item(server, "nofps")
    item.info["formats"][0].pop("fps")
    st, r = _api(server, session, "/api/fit-estimate", {"item_id": "nofps", "size_mb": 10, "lengths": [10]})
    assert st == 200 and r["fits"][0]["label"].startswith("1080p60"), r
