"""
Merging clips.

  * Trimmer "Merge into one video": every clip's segments, in the strip's order, one file
    (trim_local.plan_merge). Re-encodes fit every input to the lead clip's size (letterbox,
    never stretched) and frame rate, sound to 48 kHz stereo; missing tracks become silence,
    a sound file gets a black picture. Original only when every file matches.
  * Downloader "Join into one clip": each segment is fetched (only its bytes), then joined by
    the same merge -- checked here with REAL downloads from a local fake site and real ffmpeg.
  * The routes: /api/trim(/plan) with merge, /api/jobs and /api/batches with join, settings,
    History "Trim again…" of a merge.

Real media is made with ffmpeg (lavfi) under test-output/phase11/pytest.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import threading
from dataclasses import asdict

import pytest

from magpie import config, worker
from magpie.engine import convert, sections
from magpie.engine import trim_local as T
from magpie.engine.ffmpeg import probe
from magpie.engine.sections import ClipRequest, download_clip
from magpie.engine.tools import NO_WINDOW
from magpie.engine.ytdl import EngineError
from test_fallback import TOOLS, clip, isolated, needs_ffmpeg, site  # noqa: F401  (fixtures)
from test_server import _item, _wait, req, server, session  # noqa: F401  (fixtures)

SAMPLES = config.ROOT / "test-output" / "phase11" / "pytest"


# --- planner units (no ffmpeg) ---------------------------------------------------------------


def _info(w, h, fps="60/1", tracks=1, dur=30.0, ext="mp4", codec="h264", kind="video", **v):
    video = None if kind == "audio" else {"index": 0, "codec": codec, "width": w, "height": h, "fps": eval(fps),
                                          "r_frame_rate": fps, "avg_frame_rate": fps, "pix_fmt": "yuv420p",
                                          "profile": "High", **v}
    first = 0 if video is None else 1
    audio = [{"index": first + k, "codec": "aac", "channels": 2, "sample_rate": 48000} for k in range(tracks)]
    return {"kind": kind, "duration": dur, "ext": ext, "size": 10_000_000, "bit_rate": 8_000_000,
            "video": video, "audio": audio}


def _graph(plan):
    a = plan.outputs[0].args
    return a[a.index("-filter_complex") + 1]


def test_merge_fits_every_clip_to_the_lead_size_and_rate():
    sources = [
        {"info": _info(1920, 1080, "60/1"), "segments": [(1, 3), (5, 6)], "name": "game.mp4"},
        {"info": _info(1080, 1920, "30/1", tracks=2), "segments": [(0, 2)], "name": "phone.mp4",
         "audio": "separate"},
        {"info": _info(0, 0, kind="audio", ext="mp3"), "segments": [(0, 1.5)], "name": "voice.mp3"},
    ]
    plan = T.plan_merge(sources, "fast_1080", {"nvenc": False})
    assert plan.ok, plan.error
    o = plan.outputs[0]
    assert o.src_index == [0, 0, 1, 2] and len(o.inputs) == 4 and o.duration == 6.5
    g = _graph(plan)
    # every picture is fitted into 1920x1080 (scaled to fit, letterboxed, square pixels) at the lead's 60 fps
    assert g.count("force_original_aspect_ratio=decrease") == 3 and g.count("pad=1920:1080:") == 3
    assert g.count("fps=60") == 3 and "color=c=black:s=1920x1080:r=60:d=1.500" in g       # the sound file
    # 2 output tracks: the phone's two; the others get silence in the second
    assert "concat=n=4:v=1:a=2" in g and g.count("anullsrc") == 3        # game 1 per segment, phone 0, voice 1
    assert plan.audio["mode"] == "separate" and plan.audio["tracks"] == [0, 1]
    notes = " ".join(plan.notes)
    assert "3 files merged" in notes and "black bars" in notes and "phone.mp4" in notes
    assert "black picture" in notes and "Silent where" in notes
    assert plan.warnings and "first track" in plan.warnings[0]                            # Fast + 2 tracks
    assert "-c:v" in o.args and "libx264" in o.args                                       # no NVENC asked


def test_merge_mixes_by_the_preset_rule():
    sources = [{"info": _info(1280, 720, tracks=2), "segments": [(0, 2)], "name": "a"},
               {"info": _info(1280, 720), "segments": [(0, 2)], "name": "b"}]
    plan = T.plan_merge(sources, "fit", {"size_mb": 10})       # Discord ready mixes by default
    assert plan.ok and plan.audio["mode"] == "one" and "amix=inputs=2" in _graph(plan)
    assert "concat=n=2:v=1:a=1" in _graph(plan) and "anullsrc" not in _graph(plan)
    hq = T.plan_merge(sources, "hq", {})                       # High quality keeps tracks apart
    assert hq.audio["mode"] == "separate" and "concat=n=2:v=1:a=2" in _graph(hq)


def test_merge_audio_preset_has_no_picture():
    sources = [{"info": _info(1920, 1080), "segments": [(0, 2)], "name": "a"},
               {"info": _info(0, 0, kind="audio", ext="wav"), "segments": [(1, 2)], "name": "b"}]
    plan = T.plan_merge(sources, "mp3", {})
    assert plan.ok and plan.outputs[0].ext == "mp3"
    assert "concat=n=2:v=0:a=1" in _graph(plan) and "[vout]" not in plan.outputs[0].args and "-vn" in plan.outputs[0].args
    silent = [{"info": _info(640, 360, tracks=0), "segments": [(0, 1)], "name": "x"},
              {"info": _info(640, 360, tracks=0), "segments": [(0, 1)], "name": "y"}]
    bad = T.plan_merge(silent, "wav", {})
    assert not bad.ok and "has sound" in bad.error


def test_discord_ready_merge_fits_the_total_length():
    sources = [{"info": _info(1920, 1080, dur=200), "segments": [(0, 100)], "name": f"c{k}"} for k in range(3)]
    plan = T.plan_merge(sources, "fit", {"size_mb": 25})
    assert plan.ok and plan.outputs[0].duration == 300
    assert plan.fit == T.fit_size(300, 25, {"width": 1920, "height": 1080, "fps": 60.0}, 1)
    assert plan.outputs[0].limit_bytes == 25_000_000 and plan.outputs[0].pass1          # two-pass, size checked
    too_long = [{"info": _info(1920, 1080, dur=4000), "segments": [(0, 3600)], "name": f"c{k}"} for k in range(3)]
    p = T.plan_merge(too_long, "fit", {"size_mb": 10})
    assert not p.ok and "Cut it to about" in p.error


def test_original_merge_only_for_matching_clips():
    same = [{"info": _info(1920, 1080), "segments": [(1, 4)], "name": "a.mp4"},
            {"info": _info(1920, 1080), "segments": [(0, 2), (5, 6)], "name": "b.mp4"}]
    assert T.merge_copy_problem(same) == ""
    plan = T.plan_merge(same, "original", {}, [[0.0, 2.0], [0.0], [4.5]])
    assert plan.ok and plan.outputs[0].concat_copy and plan.outputs[0].src_index == [0, 1, 1]
    assert plan.outputs[0].inputs == [["-f", "concat", "-safe", "0"]] and "copy" in plan.outputs[0].args
    assert plan.outputs[0].snap["cut"] == 0.0 and any("keyframe" in w for w in plan.warnings)
    for other, why in ((_info(1280, 720), "1280×720 vs 1920×1080"), (_info(1920, 1080, "30/1"), "30 fps vs 60 fps"),
                       (_info(1920, 1080, codec="hevc"), "HEVC"), (_info(1920, 1080, tracks=2), "2 sound tracks"),
                       (_info(1920, 1080, ext="mkv"), ".mkv vs .mp4")):
        msg = T.merge_copy_problem([same[0], {"info": other, "name": "odd.mp4"}])
        assert "odd.mp4" in msg and "a.mp4" in msg and why in msg, (why, msg)
        p = T.plan_merge([same[0], {"info": other, "segments": [(0, 1)], "name": "odd.mp4"}], "original", {})
        assert not p.ok and p.error == msg


def test_merge_input_checks():
    a = {"info": _info(640, 360), "segments": [(0, 1)], "name": "a"}
    assert not T.plan_merge([a], "nope", {}).ok
    assert not T.plan_merge([], "hq", {}).ok
    assert not T.plan_merge([a, {"info": {"kind": "image"}, "segments": None, "name": "pic.png"}], "hq", {}).ok
    bad = T.plan_merge([a, {"info": _info(640, 360, dur=5), "segments": [(9, 12)], "name": "b"}], "hq", {})
    assert not bad.ok and bad.error.startswith("b:")
    many = [{"info": _info(640, 360), "segments": [(k, k + 0.5) for k in range(26)], "name": f"m{n}"} for n in (1, 2)]
    assert "more than 50" in T.plan_merge(many, "hq", {}).error
    sound_only = [{"info": _info(0, 0, kind="audio"), "segments": None, "name": "s"}] * 2
    assert not T.plan_merge(sound_only, "hq", {}).ok and T.plan_merge(sound_only, "mp3", {}).ok


def test_commands_read_each_input_from_its_own_file():
    sources = [{"info": _info(640, 360), "segments": [(1, 2)], "name": "a"},
               {"info": _info(640, 360), "segments": [(3, 4), (5, 6)], "name": "b"}]
    o = asdict(T.plan_merge(sources, "hq", {}).outputs[0])
    cmd = T.command(o, ["A.mp4", "B.mp4"], "out.mp4")
    assert [cmd[i + 1] for i, x in enumerate(cmd) if x == "-i"] == ["A.mp4", "B.mp4", "B.mp4"]
    assert cmd[:4] == ["-ss", "1.000", "-t", "1.000"]
    with pytest.raises(ValueError):
        T.command(o, ["A.mp4"], "out.mp4")                    # an input points past the list
    single = asdict(T.plan_trim(sources[0]["info"], [(1, 2)], "hq", {}).outputs[0])
    assert T.command(single, "A.mp4", "o.mp4").count("A.mp4") == 1       # one file still works as before
    text = T.concat_list_text(["C:\\a.mp4", "D:\\it's.mkv"], [[1, 2], [3, 4]], [0, 1])
    assert "file 'C:\\a.mp4'\ninpoint 1.000\noutpoint 2.000" in text and "file 'D:\\it'\\''s.mkv'" in text


# --- real merges with ffmpeg -------------------------------------------------------------------


def _ff(*args):
    r = subprocess.run([TOOLS.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *args], capture_output=True,
                       text=True, timeout=180, creationflags=NO_WINDOW)
    assert r.returncode == 0, r.stderr


@pytest.fixture(scope="module")
def media():
    if not TOOLS.ffmpeg:
        pytest.skip("ffmpeg not found")
    if SAMPLES.exists():
        shutil.rmtree(SAMPLES)
    SAMPLES.mkdir(parents=True)
    wide = SAMPLES / "wide two tracks.mp4"         # 640x360 30 fps, game + mic
    _ff("-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=4", "-f", "lavfi", "-i", "sine=f=440:d=4",
        "-f", "lavfi", "-i", "sine=f=880:d=4", "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "libx264",
        "-preset", "ultrafast", "-g", "15", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ac", "2", str(wide))
    tall = SAMPLES / "tall.mkv"                    # 360x640 (phone) 25 fps, one mono 44.1 kHz track
    _ff("-f", "lavfi", "-i", "testsrc=size=360x640:rate=25:duration=3", "-f", "lavfi",
        "-i", "sine=f=330:d=3:sample_rate=44100", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "libopus", "-ac", "1", str(tall))
    voice = SAMPLES / "voice.mp3"
    _ff("-f", "lavfi", "-i", "sine=f=550:d=2", "-c:a", "libmp3lame", str(voice))
    copy = SAMPLES / "wide copy.mp4"
    shutil.copy(wide, copy)
    return {"wide": wide, "tall": tall, "voice": voice, "copy": copy}


def _run_merge(sources, files, preset, options, out_name, tmp_path):
    """Plan with trim_local.plan_merge, run through the real worker function (run_trim)."""
    plan = T.plan_merge(sources, preset, options)
    assert plan.ok, plan.error
    dest = tmp_path / "out"
    job = {"job_id": f"m{preset}", "tool": "trim", "src": str(files[0]), "srcs": [str(f) for f in files],
           "dest": str(dest), "name": out_name, "output": asdict(plan.outputs[0]), "preset": preset}
    res = worker.run_trim(job, TOOLS, lambda ev: None, threading.Event())
    return plan, res


def _streams(path):
    info = probe(TOOLS.ffprobe, path)
    return info, [s for s in info["streams"] if s["codec_type"] == "video"], \
        [s for s in info["streams"] if s["codec_type"] == "audio"]


@needs_ffmpeg
def test_real_merge_of_clips_with_different_sizes_rates_and_tracks(media, tmp_path):
    files = [media["wide"], media["tall"], media["voice"]]
    infos = [convert.probe(TOOLS.ffprobe, f) for f in files]
    sources = [{"info": infos[0], "segments": [(0.5, 2.5)], "name": "wide", "audio": "separate"},
               {"info": infos[1], "segments": [(0, 1), (2, 3)], "name": "tall"},
               {"info": infos[2], "segments": [(0, 1)], "name": "voice"}]
    plan, res = _run_merge(sources, files, "hq", {}, "merged.mp4", tmp_path)
    info, vs, aus = _streams(res["path"])
    assert len(vs) == 1 and (vs[0]["width"], vs[0]["height"]) == (640, 360)          # the lead's size
    assert vs[0]["r_frame_rate"] == "30/1" and vs[0]["avg_frame_rate"] == "30/1"       # the lead's rate, constant
    assert len(aus) == 2 and all(int(a["sample_rate"]) == 48000 and a["channels"] == 2 for a in aus)
    total = 2 + 1 + 1 + 1
    assert abs(float(info["format"]["duration"]) - total) < 0.1
    for s in vs + aus:
        assert abs(float(s["duration"]) - total) < 0.1, s                              # in sync to the end
    # the phone clip is letterboxed (black at the sides), not stretched: sample a frame
    frame = tmp_path / "f.png"
    _ff("-ss", "2.6", "-i", res["path"], "-frames:v", "1", "-vf", "crop=60:360:0:0,scale=1:1", str(frame))
    px = subprocess.run([TOOLS.ffmpeg, "-v", "error", "-i", str(frame), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                        capture_output=True, creationflags=NO_WINDOW).stdout
    assert max(px) < 24                                                                # the left bar is black


@needs_ffmpeg
def test_real_discord_ready_merge_fits_the_total(media, tmp_path):
    files = [media["wide"], media["tall"]]
    sources = [{"info": convert.probe(TOOLS.ffprobe, f), "segments": None, "name": f.name} for f in files]
    plan, res = _run_merge(sources, files, "fit", {"size_mb": 1}, "discord.mp4", tmp_path)
    info, vs, aus = _streams(res["path"])
    assert 0 < int(info["format"]["size"]) <= 1_000_000
    assert abs(float(info["format"]["duration"]) - 7.0) < 0.15 and len(aus) == 1          # 4 s + 3 s, mixed
    assert vs[0]["codec_name"] == "h264" and aus[0]["codec_name"] == "aac"


@needs_ffmpeg
def test_real_original_merge_is_a_stream_copy(media, tmp_path):
    files = [media["wide"], media["copy"]]
    infos = [convert.probe(TOOLS.ffprobe, f) for f in files]
    sources = [{"info": i, "segments": None, "name": f.name} for i, f in zip(infos, files)]
    plan, res = _run_merge(sources, files, "original", {}, "copied.mp4", tmp_path)
    assert plan.outputs[0].concat_copy and res["path"].endswith("copied.mp4")

    def packets(path):
        r = subprocess.run([TOOLS.ffprobe, "-v", "error", "-select_streams", "v:0", "-count_packets",
                            "-show_entries", "stream=nb_read_packets,codec_name,profile,width,height",
                            "-of", "json", str(path)], capture_output=True, text=True, creationflags=NO_WINDOW)
        return json.loads(r.stdout)["streams"][0]
    src, out = packets(files[0]), packets(res["path"])
    assert int(out["nb_read_packets"]) == 2 * int(src["nb_read_packets"])               # every packet, untouched
    assert {k: out[k] for k in ("codec_name", "profile", "width", "height")} == \
        {k: src[k] for k in ("codec_name", "profile", "width", "height")}
    _, _, aus = _streams(res["path"])
    assert len(aus) == 2                                                                 # both tracks kept
    # a mismatched file is refused before anything runs
    bad = T.plan_merge([sources[0], {"info": convert.probe(TOOLS.ffprobe, media["tall"]), "segments": None,
                                     "name": "tall.mkv"}], "original", {})
    assert not bad.ok and "tall.mkv" in bad.error


# --- Downloader: Join into one clip (real downloads from the local fake site) -------------------


def _dl(site, isolated, **kw):
    site.refuse_first = 0
    url = f"http://127.0.0.1:{site.server_port}/clip.mp4"
    return download_clip(ClipRequest(url, dest=str(isolated["tmp"] / "out"), **kw), TOOLS, isolated["settings"])


@needs_ffmpeg
def test_join_two_sections_into_one_watch_mp4(site, isolated):
    r = _dl(site, isolated, preset="h264", segments=[[0.5, 1.5], [2.5, 3.5]])
    assert r.method.startswith("join 2: one-pass") and r.path.suffix == ".mp4"
    assert (r.start, r.end, r.seconds) == (0.5, 3.5, 2.0)
    assert list(r.path.parent.iterdir()) == [r.path]                                    # ONE file
    info, vs, aus = _streams(r.path)
    assert abs(float(info["format"]["duration"]) - 2.0) < 0.1
    assert vs[0]["codec_name"] == "h264" and aus[0]["codec_name"] == "aac" and int(aus[0]["sample_rate"]) == 48000
    assert info["format"]["tags"].get("title") == "Fake clip"
    assert r.path.name == "Fake clip.mp4"
    assert not list((isolated["tmp"] / "tmp").glob("job*"))                              # temp cleaned


@needs_ffmpeg
def test_join_discord_ready_fits_the_total_length(site, isolated):
    r = _dl(site, isolated, preset="fit", size_mb=1, segments=[[0, 1.5], [2, 3.5]])
    assert r.method.endswith("-> fit") and r.path.stat().st_size <= 1_000_000
    assert abs(float(probe(TOOLS.ffprobe, r.path)["format"]["duration"]) - 3.0) < 0.15


@needs_ffmpeg
def test_join_mp3_and_original(site, isolated):
    r = _dl(site, isolated, preset="mp3", segments=[[0, 1], [3, 4]])
    info, vs, aus = _streams(r.path)
    assert r.path.suffix == ".mp3" and not [v for v in vs if not v.get("disposition", {}).get("attached_pic")]
    assert abs(float(info["format"]["duration"]) - 2.0) < 0.1
    o = _dl(site, isolated, preset="original", trim="precise", segments=[[0.5, 1.5], [2, 3]])
    assert o.method.startswith("join 2: original") and o.path.suffix == ".mp4"
    assert abs(float(probe(TOOLS.ffprobe, o.path)["format"]["duration"]) - 2.0) < 0.25


@needs_ffmpeg
def test_join_refuses_before_fetching_when_the_total_cannot_fit(site, isolated):
    isolated["state"]["duration"] = 3 * 3600
    with pytest.raises(EngineError) as e:
        _dl(site, isolated, preset="fit", size_mb=1, segments=[[0, 3600], [3600, 7200]])
    assert e.value.err.code == "fit" and "all 2 parts together" in e.value.err.message
    assert site.requests == 0


def test_join_parts_are_checked():
    assert sections._join_parts([[1, 2], [None, 3], [4, None]], 10) == [(1, 2), (0, 3), (4, 10)]
    for bad in ([[1, 2]], "x", [[1, 2], [5]], [[1, 2], [12, 13]], [[1, 2], [3, 3.01]], [[-1, 2], [3, 4]]):
        with pytest.raises(EngineError):
            sections._join_parts(bad, 10)
    with pytest.raises(EngineError) as e:
        sections._join_parts([[1, 2], [3, None]], None)
    assert "length is unknown" in e.value.err.message


# --- routes ----------------------------------------------------------------------------------


def _api(server, session, path, body=None, method="POST"):
    status, _, raw = req(server, method, path, body, headers=session["api"])
    return status, json.loads(raw or b"{}")


def test_jobs_join_makes_one_job(server, session, tmp_path):
    item = _item(server, "joinme")
    item.info.update({"duration": 600})
    body = {"item_id": "joinme", "preset": "h264", "dest": str(tmp_path),
            "segments": [{"start": 1, "end": 5}, {"start": 8, "end": 9}]}
    st, r = _api(server, session, "/api/jobs", {**body, "join": True})
    assert st == 200 and len(r["jobs"]) == 1, r
    j = r["jobs"][0]
    q = server["ctx"].jobs.get(j["id"]).request
    assert q["segments"] == [[1, 5], [8, 9]] and (q["start"], q["end"]) == (1, 9)
    assert j["joined"] and j["part"] == "2 parts joined" and not j["merge"]
    assert len(_api(server, session, "/api/jobs", body)[1]["jobs"]) == 2                   # separate files
    one = _api(server, session, "/api/jobs", {**body, "join": True, "segments": [{"start": 1, "end": 5}]})[1]
    assert len(one["jobs"]) == 1 and "segments" not in server["ctx"].jobs.get(one["jobs"][0]["id"]).request
    assert _api(server, session, "/api/jobs", {**body, "join": "yes"})[0] == 400
    assert "segments" in __import__("magpie.worker", fromlist=["x"])._FIELDS


def test_batch_join_gives_each_item_one_job(server, session, tmp_path):
    assert _api(server, session, "/api/settings", {"batch_delay_seconds": 0})[0] == 200
    items = [{"url": "https://www.twitch.tv/videos/21", "index": 1, "title": "a",
              "segments": [{"start": 1, "end": 2}, {"start": 5, "end": 7}]},
             {"url": "https://www.twitch.tv/videos/22", "index": 2, "title": "b"}]
    body = {"kind": "multi", "title": "Joins", "items": items,
            "options": {"preset": "h264", "quality": "best", "dest": str(tmp_path), "join": True}}
    st, r = _api(server, session, "/api/batches", body)
    assert st == 200, r
    b = server["ctx"].batches.get(r["batch"]["id"])
    got = {it.index: it for it in b.items}
    assert got[1].request["segments"] == [[1, 2], [5, 7]]
    assert [(s["start"], s["end"]) for s in got[1].segments] == [(1, 7)]
    assert "segments" not in got[2].request and b.options["join"] is True
    server["ctx"].batches.cancel(b.id)
    assert _api(server, session, "/api/batches", {**body, "options": {**body["options"], "join": 1}})[0] == 400


@pytest.fixture
def two_clips(server, session, tmp_path):
    if not TOOLS.ffmpeg:
        pytest.skip("ffmpeg not found")
    a, b = tmp_path / "first.mp4", tmp_path / "second.mp4"
    _ff("-f", "lavfi", "-i", "testsrc2=size=320x240:rate=30:duration=3", "-f", "lavfi", "-i", "sine=d=3",
        "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(a))
    _ff("-f", "lavfi", "-i", "testsrc2=size=240x320:rate=25:duration=2", "-c:v", "libx264", "-preset",
        "ultrafast", str(b))
    st, r = _api(server, session, "/api/local/probe", {"paths": [str(a), str(b)]})
    assert st == 200
    return r["files"], a, b


def test_trim_merge_plan_job_and_trim_again(server, session, two_clips, tmp_path):
    (fa, fb), a, b = two_clips
    items = [{"file_id": fa["id"], "segments": [{"start": 0.5, "end": 2}], "preset": "fast_720",
              "options": {"audio": "auto"}},
             {"file_id": fb["id"], "segments": [{"start": None, "end": None}], "preset": "fast_720",
              "options": {"audio": "auto"}}]
    st, r = _api(server, session, "/api/trim/plan", {"items": items, "merge": True})
    assert st == 200, r
    m = r["merge"]
    assert m["plan"]["ok"] and m["name"] == "first + 1 more.mp4" and m["dest"] == str(tmp_path)
    assert m["plan"]["outputs"][0]["src_index"] == [0, 1] and "args" not in m["plan"]["outputs"][0]
    assert len(r["plans"]) == 2                                   # each clip's own plan too (sound menu)
    assert "merge" not in _api(server, session, "/api/trim/plan", {"items": items})[1]

    st, r = _api(server, session, "/api/trim", {"items": items, "merge": True})
    assert st == 200 and len(r["jobs"]) == 1, r
    j = r["jobs"][0]
    assert j["merge"] and j["tool"] == "trimmer" and j["file_id"] == fa["id"]
    q = server["ctx"].jobs.get(j["id"]).request
    assert q["srcs"] == [str(a), str(b)] and q["name"] == "first + 1 more.mp4"
    done = _wait(lambda: next((x for x in _api(server, session, "/api/jobs", method="GET")[1]["jobs"]
                               if x["id"] == j["id"] and x["status"] == "done"), None))
    assert done
    entry = _wait(lambda: next((e for e in _api(server, session, "/api/history?kind=downloads&tool=trimmer",
                                                method="GET")[1]["entries"] if e["id"] == j["id"]), None))
    assert [x["path"] for x in entry["options"]["merge"]] == [str(a), str(b)]
    st, again = _api(server, session, f"/api/history/downloads/{j['id']}/retrim", {})
    assert st == 200 and [f["id"] for f in again["files"]] == [fa["id"], fb["id"]]
    assert again["settings"]["merge"][0]["segments"] == [[0.5, 2]]

    # refusals
    assert _api(server, session, "/api/trim", {"items": items[:1], "merge": True})[0] == 400
    assert _api(server, session, "/api/trim/plan", {"items": items, "merge": "yes"})[0] == 400
    st, r = _api(server, session, "/api/trim", {"items": [{**i, "preset": "original"} for i in items], "merge": True})
    assert st == 400 and "match exactly" in r["error"]["message"]


def test_new_settings_are_validated(server, session):
    assert _api(server, session, "/api/settings", {"join_segments": True})[0] == 200
    assert _api(server, session, "/api/settings", {"join_segments": "on"})[0] == 400
    t = {**config.DEFAULT_SETTINGS["trimmer"], "merge": True}
    st, r = _api(server, session, "/api/settings", {"trimmer": t})
    assert st == 200 and r["settings"]["trimmer"]["merge"] is True
    assert _api(server, session, "/api/settings", {"trimmer": {**t, "merge": 1}})[0] == 400
    assert "join_segments" in __import__("magpie.diagnostics", fromlist=["x"]).SAFE_SETTINGS
