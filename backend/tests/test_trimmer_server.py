"""
Clip Trimmer endpoints against the real local server (fake worker,
temporary data folder): preview (direct vs 540p proxy) and /local-preview/<id>
with Range, the plan + trim routes, the jobs in the shared queue (tool trimmer)
and the history ("Trim again…", Copy file), the clipboard route, the settings;
plus the abuse they must refuse (unknown/odd ids, missing token, bad bodies).

Sample media is made with ffmpeg (lavfi) under test-output/phase7/server.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import time

import pytest

from test_server import _wait, req, server, session, site  # noqa: F401  (fixtures)

from magpie import config, desktop
from magpie.engine.tools import find_tools

TOOLS = find_tools(None, None)
pytestmark = pytest.mark.skipif(not (TOOLS.ffmpeg and TOOLS.ffprobe), reason="FFmpeg not found")
SAMPLES = config.ROOT / "test-output" / "phase7" / "server"


def _ff(*args):
    r = subprocess.run([TOOLS.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *args], capture_output=True,
                       text=True, timeout=120)
    assert r.returncode == 0, r.stderr


@pytest.fixture(scope="module")
def media():
    if SAMPLES.exists():
        shutil.rmtree(SAMPLES)
    SAMPLES.mkdir(parents=True)
    h264 = SAMPLES / "game.mp4"
    _ff("-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=6", "-f", "lavfi", "-i", "sine=d=6",
        "-f", "lavfi", "-i", "sine=f=880:d=6", "-map", "0:v", "-map", "1:a", "-map", "2:a",
        "-c:v", "libx264", "-preset", "ultrafast", "-g", "30", "-c:a", "aac", str(h264))
    hevc = SAMPLES / "phone.mp4"
    _ff("-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=2", "-f", "lavfi", "-i", "sine=d=2",
        "-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=error", "-tag:v", "hvc1",
        "-c:a", "aac", str(hevc))
    song = SAMPLES / "song.mp3"
    _ff("-f", "lavfi", "-i", "sine=d=3", "-c:a", "libmp3lame", str(song))
    return {"h264": h264, "hevc": hevc, "song": song, "dir": SAMPLES}


def api(server, session, path, body=None, method="POST"):
    status, headers, raw = req(server, method, path, body, headers=session["api"])
    try:
        data = json.loads(raw) if raw else None
    except ValueError:
        data = raw
    return status, data


def add(server, session, *paths):
    status, r = api(server, session, "/api/local/probe", {"paths": [str(p) for p in paths]})
    assert status == 200, r
    return r["files"]


def _wait_job(server, session, job_id, statuses=("done", "error", "cancelled")):
    def get():
        jobs = api(server, session, "/api/jobs", method="GET")[1]["jobs"]
        j = next((x for x in jobs if x["id"] == job_id), None)
        return j if j and j["status"] in statuses else None
    return _wait(get)


# --- preview ----------------------------------------------------------------------------


def test_playable_file_is_served_directly(server, session, media):
    f = add(server, session, media["h264"])[0]
    status, r = api(server, session, "/api/trim/preview", {"file_id": f["id"]})
    assert status == 200 and r == {"mode": "direct", "src": f"/local/{f['id']}", "status": "done", "reason": ""}


def test_hevc_gets_a_proxy_served_by_id_with_range(server, session, media):
    f = add(server, session, media["hevc"])[0]
    status, r = api(server, session, "/api/trim/preview", {"file_id": f["id"]})
    assert status == 200 and r["mode"] == "proxy" and "HEVC" in r["reason"]
    assert str(media["hevc"]) not in json.dumps(r)

    def ready():
        s, x = api(server, session, "/api/trim/preview", {"file_id": f["id"]})
        return x if x["status"] in ("done", "error") else None
    done = _wait(ready, timeout=60)
    assert done["status"] == "done" and done["src"] == f"/local-preview/{f['id']}"
    status, headers, body = req(server, "GET", done["src"], headers={**session["page"], "Range": "bytes=0-99"})
    assert status == 206 and len(body) == 100 and headers["content-type"] == "video/mp4"
    assert headers["content-range"].startswith("bytes 0-99/")
    proxy = server["tmp"] / "tmp" / "previews" / f"{f['id']}.mp4"
    assert proxy.is_file()
    # forgetting the file deletes its proxy and the route stops serving it
    assert api(server, session, "/api/local/forget", {"ids": [f["id"]]})[1]["forgotten"] == 1
    assert not proxy.exists()
    assert req(server, "GET", done["src"], headers=session["page"])[0] == 404


def test_force_proxy_when_the_window_cant_play_it(server, session, media):
    f = add(server, session, media["h264"])[0]
    status, r = api(server, session, "/api/trim/preview", {"file_id": f["id"], "force_proxy": True})
    assert status == 200 and r["mode"] == "proxy"


@pytest.mark.parametrize("fid", ["nope", "../../etc", "..%2F..%2Fsettings.json", "a" * 100, "C:%5Cx.mp4",
                                 "%00", "previews"])
def test_local_preview_refuses_unknown_ids(server, session, fid):
    assert req(server, "GET", f"/local-preview/{fid}", headers=session["page"])[0] == 404


def test_local_preview_of_a_file_without_a_proxy_is_404(server, session, media):
    f = add(server, session, media["h264"])[0]
    assert req(server, "GET", f"/local-preview/{f['id']}", headers=session["page"])[0] == 404


def test_preview_and_trim_need_the_session(server, media, session):
    f = add(server, session, media["h264"])[0]
    assert req(server, "GET", f"/local-preview/{f['id']}")[0] == 403                 # no cookie
    assert req(server, "POST", "/api/trim/preview", {"file_id": f["id"]}, headers=session["page"])[0] == 403
    assert req(server, "POST", "/api/trim", {"items": []}, headers=session["page"])[0] == 403
    assert req(server, "POST", "/api/clipboard/file", {"job_id": "x"}, headers=session["page"])[0] == 403
    evil = {**session["api"], "Origin": "https://evil.example"}
    assert req(server, "POST", "/api/trim/plan", {"items": []}, headers=evil)[0] == 403


@pytest.mark.parametrize("body", [{}, {"file_id": "nope"}, {"file_id": 5}, {"file_id": ["x"]}, {"file_id": "a" * 500}])
def test_preview_refuses_bad_ids(server, session, body):
    assert api(server, session, "/api/trim/preview", body)[0] == 404


# --- plan + trim -------------------------------------------------------------------------


def test_plan_describes_without_leaking_args_or_paths(server, session, media):
    f = add(server, session, media["h264"])[0]
    status, r = api(server, session, "/api/trim/plan", {"items": [
        {"file_id": f["id"], "segments": [{"start": 1, "end": 3}], "preset": "fit", "options": {"size_mb": 10}},
        {"file_id": f["id"], "segments": [{"start": 1, "end": 3}, {"start": 4, "end": 5}], "preset": "fast_720",
         "options": {"join": True}},
        {"file_id": f["id"], "segments": [{"start": 2.5, "end": 4}], "preset": "original", "options": {}},
    ]})
    assert status == 200, r
    fit, joined, orig = r["plans"]
    assert fit["plan"]["ok"] and fit["plan"]["fit"]["limit_bytes"] == 10_000_000
    assert fit["plan"]["audio"]["mode"] == "mix" and len(fit["plan"]["audio"]["labels"]) == 2
    assert fit["names"] == ["game (trim 0m01s-0m03s).mp4"] and fit["dest"] == str(media["dir"])
    assert len(joined["plan"]["outputs"]) == 1 and joined["names"] == ["game (trim 0m01s-0m05s).mp4"]
    # Original: the real keyframe (-g 30 at 30 fps: one every second) before 2.5 s is 2.0 s
    assert orig["plan"]["outputs"][0]["snap"]["cut"] == 2.0 and "0.50 s earlier" in orig["plan"]["description"]
    text = json.dumps(r)
    assert "-filter_complex" not in text and "libx264" not in text and '"args"' not in text


def test_plan_reports_impossible_fit_and_bad_input(server, session, media):
    f = add(server, session, media["h264"])[0]
    status, r = api(server, session, "/api/trim/plan", {"items": [
        {"file_id": f["id"], "segments": [], "preset": "fit", "options": {"size_mb": 1}}]})
    assert status == 200 and r["plans"][0]["plan"]["ok"]                 # 6 s fits in 1 MB at 480p or less
    for bad, code in [
        ({"items": [{"file_id": f["id"], "preset": "nope"}]}, 400),
        ({"items": [{"file_id": f["id"], "preset": "fit", "options": {"size_mb": 0}}]}, 400),
        ({"items": [{"file_id": f["id"], "preset": "fit", "options": {"audio": "x"}}]}, 400),
        ({"items": [{"file_id": f["id"], "preset": "fit", "segments": [{"start": 3, "end": 1}]}]}, 400),
        ({"items": [{"file_id": f["id"], "preset": "fit", "segments": [{"start": -1, "end": 1}]}]}, 400),
        ({"items": [{"file_id": f["id"], "preset": "fit", "segments": "0-3"}]}, 400),
        ({"items": [{"file_id": "nope", "preset": "fit"}]}, 404),
        ({"items": []}, 400), ({"items": "x"}, 400), ({}, 400),
        ({"items": [{"file_id": f["id"], "preset": "fit"}], "dest_mode": "folder", "dest": "relative\\x"}, 400),
        ({"items": [{"file_id": f["id"], "preset": "fit"}], "dest_mode": "elsewhere"}, 400),
    ]:
        assert api(server, session, "/api/trim/plan", bad)[0] == code, bad


def test_trim_jobs_history_trim_again_and_copy_file(server, session, media, tmp_path, monkeypatch):
    src = tmp_path / "match.mp4"
    shutil.copy(media["h264"], src)
    f = add(server, session, src)[0]
    status, r = api(server, session, "/api/trim", {"items": [
        {"file_id": f["id"], "segments": [{"start": 1, "end": 2}, {"start": 3, "end": 4.5}], "preset": "fast_720",
         "options": {"audio": "t1"}}]})
    assert status == 200, r
    assert len(r["jobs"]) == 2 and all(j["tool"] == "trimmer" for j in r["jobs"])
    j = r["jobs"][0]
    assert j["target_label"] == "Fast export 720p" and j["part"] == "1 of 2" and j["start"] == 1 and j["end"] == 2
    done = _wait_job(server, session, j["id"])
    assert done["status"] == "done" and done["path"] == str(tmp_path / "match (trim 0m01s-0m02s).mp4")
    _wait_job(server, session, r["jobs"][1]["id"])

    # the clipboard gets the file itself (the real clipboard is left alone in tests)
    copied = []
    monkeypatch.setattr(desktop, "copy_file", lambda p: copied.append(p))
    status, c = api(server, session, "/api/clipboard/file", {"job_id": j["id"]})
    assert status == 200 and copied == [done["path"]] and c["name"] == "match (trim 0m01s-0m02s).mp4"

    def entry():
        es = api(server, session, "/api/history?kind=downloads&tool=trimmer", method="GET")[1]["entries"]
        return next((e for e in es if e["id"] == j["id"]), None)
    e = _wait(entry)
    assert e["tool"] == "trimmer" and e["url"] == str(src) and e["preset"] == "fast_720"
    assert e["options"]["segments"] == [[1, 2], [3, 4.5]] and e["options"]["options"]["audio"] == "t1"
    status, again = api(server, session, f"/api/history/downloads/{j['id']}/retrim", {})
    assert status == 200 and again["file"]["id"] == f["id"] and again["settings"]["preset"] == "fast_720"
    status, _ = api(server, session, f"/api/history/downloads/{j['id']}/copy_file", {})
    assert status == 200 and copied[-1] == done["path"]
    status, c = api(server, session, "/api/clipboard/file", {"history_id": j["id"]})
    assert status == 200 and copied[-1] == done["path"]
    # the original moved away: Trim again says so
    src.unlink()
    assert api(server, session, f"/api/history/downloads/{j['id']}/retrim", {})[0] == 404


@pytest.mark.parametrize("body", [{"job_id": "nope"}, {"job_id": 5}, {"job_id": ["x"]}, {"history_id": "nope"},
                                  {"history_id": {"a": 1}}, {}])
def test_clipboard_refuses_unknown_jobs(server, session, body, monkeypatch):
    monkeypatch.setattr(desktop, "copy_file", lambda p: pytest.fail("must not copy"))
    status, _ = api(server, session, "/api/clipboard/file", body)
    assert status in (400, 404)


def test_clipboard_refuses_unfinished_jobs(server, session, media, tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, "copy_file", lambda p: pytest.fail("must not copy"))
    slow = tmp_path / "slow.mp4"                         # the fake worker sleeps on "slow" paths
    shutil.copy(media["h264"], slow)
    f = add(server, session, slow)[0]
    jid = api(server, session, "/api/trim", {"items": [{"file_id": f["id"], "preset": "original",
                                                        "segments": [{"start": 0, "end": 1}]}]})[1]["jobs"][0]["id"]
    assert api(server, session, "/api/clipboard/file", {"job_id": jid})[0] == 404
    api(server, session, f"/api/jobs/{jid}/cancel", {})
    _wait_job(server, session, jid)


def test_retrim_only_for_trimmer_entries(server, session, media, tmp_path):
    src = tmp_path / "pic.mp4"
    shutil.copy(media["h264"], src)
    f = add(server, session, src)[0]
    job = api(server, session, "/api/convert", {"items": [{"file_id": f["id"], "target": "mkv"}]})[1]["jobs"][0]
    _wait_job(server, session, job["id"])
    _wait(lambda: api(server, session, "/api/history?kind=downloads&tool=converter", method="GET")[1]["entries"])
    time.sleep(0.2)
    assert api(server, session, f"/api/history/downloads/{job['id']}/retrim", {})[0] == 400


def test_sound_file_presets(server, session, media):
    f = add(server, session, media["song"])[0]
    status, r = api(server, session, "/api/trim/plan", {"items": [
        {"file_id": f["id"], "preset": "fit", "segments": [{"start": 0, "end": 2}]},
        {"file_id": f["id"], "preset": "mp3", "segments": [{"start": 0, "end": 2}]}]})
    assert status == 200
    assert not r["plans"][0]["plan"]["ok"] and r["plans"][1]["plan"]["ok"]
    assert api(server, session, "/api/trim", {"items": [
        {"file_id": f["id"], "preset": "fit", "segments": [{"start": 0, "end": 2}]}]})[0] == 400


def test_trim_to_a_folder(server, session, media, tmp_path):
    out = tmp_path / "Clips"
    out.mkdir()
    f = add(server, session, media["h264"])[0]
    status, r = api(server, session, "/api/trim", {"items": [{"file_id": f["id"], "preset": "hq",
                                                               "segments": [{"start": 0, "end": 1}]}],
                                                    "dest_mode": "folder", "dest": str(out)})
    assert status == 200 and r["jobs"][0]["dest"] == str(out)
    assert _wait_job(server, session, r["jobs"][0]["id"])["path"].startswith(str(out))
    assert r["settings"]["recent_dirs"][0] == str(out)


# --- settings and catalog -------------------------------------------------------------------


def test_catalog_lists_trim_presets(server, session):
    cat = api(server, session, "/api/state", method="GET")[1]["catalog"]
    ids = [p["id"] for p in cat["trim_presets"]]
    assert ids[:4] == ["fit", "fast_1080", "fast_720", "hq"]
    assert {"original", "h264", "h264_pcm", "dnxhr_sq", "dnxhr_hq", "wav", "mp3", "m4a"} <= set(ids)
    assert cat["fit_sizes"] == [10, 25, 50]
    # Grouped by card, in the order the window shows them
    assert cat["trim_cards"] == ["discord", "fast", "hq", "audio", "original", "custom"]
    group = {p["id"]: p["group"] for p in cat["trim_presets"]}
    assert group["fit"] == "discord" and group["fast_720"] == "fast" and group["m4a"] == "audio"
    assert {k for k, g in group.items() if g == "custom"} == {"h264", "h264_pcm", "dnxhr_sq", "dnxhr_hq"}


def test_trimmer_settings_are_validated(server, session):
    good = {"preset": "hq", "fast": "fast_720", "audio": "m4a", "more": "dnxhr_sq", "size_mb": 25, "hq_gpu": True,
            "join": True, "dest_mode": "next", "dest": None}
    status, r = api(server, session, "/api/settings", {"trimmer": good, "trim_template": "{name} cut.{ext}"})
    assert status == 200 and r["settings"]["trimmer"] == {**good, "merge": False}   # merge is off by default
    assert r["settings"]["trim_template"] == "{name} cut.{ext}"
    for bad in [{"preset": "x"}, {"more": "fit"}, {"more": "mp3"}, {"fast": "hq"}, {"audio": "h264"}, {"size_mb": 0}, {"size_mb": "10"}, {"dest_mode": "nope"},
                {"dest_mode": "folder", "dest": "relative"}, "x"]:
        assert api(server, session, "/api/settings", {"trimmer": bad})[0] == 400, bad
    assert api(server, session, "/api/settings", {"trim_template": "x" * 400})[0] == 400
    assert api(server, session, "/api/settings", {"last_tab": "trimmer"})[0] == 200
