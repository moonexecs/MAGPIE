"""
The download archive, playlist rows, and the batch state machine
(pause / resume / cancel / retry, politeness delay, concurrency, archive skip).

The batch tests use a fake JobManager (jobs finish when the test says so) and
a fake clock, and call BatchManager.dispatch() directly: no threads, no timing.
"""
from __future__ import annotations

import itertools

import pytest

from magpie.batch import YOUTUBE_MAX_PARALLEL, BatchManager, failed_list_text
from magpie.engine.archive import Archive, archive_key, key_from_info
from magpie.engine.playlist import availability, normalize_entry, playlist_url
from magpie.jobs import Job

# --- archive ---------------------------------------------------------------------------


def test_archive_key_format():
    assert archive_key("Youtube", "abcdefghijk") == "youtube abcdefghijk"
    assert archive_key("TwitchClips", "Abc-123_x") == "twitchclips Abc-123_x"
    assert key_from_info({"ie_key": "Youtube", "id": "abc"}) == "youtube abc"
    assert key_from_info({"extractor_key": "TikTok", "id": "7589"}) == "tiktok 7589"
    for bad in (("", "x"), ("Youtube", ""), ("You tube", "x"), ("Youtube", "a b"), ("Youtube", "a\nb"),
                (None, None)):
        assert archive_key(*bad) is None, bad


def test_archive_add_and_reload(tmp_path):
    path = tmp_path / "archive.txt"
    a = Archive(path)
    assert "youtube abc" not in a
    assert a.add("youtube abc") is True
    assert a.add("youtube abc") is False                     # once only
    assert a.add(None) is False
    assert "youtube abc" in a and len(a) == 1
    # yt-dlp's --download-archive format: "<extractor> <id>" per line
    assert path.read_text(encoding="utf-8") == "youtube abc\n"
    path.write_text(path.read_text() + "Twitch 99\n\n  junk  \n", encoding="utf-8")
    b = Archive(path)
    assert "youtube abc" in b and "twitch 99" in b and len(b) == 2


# --- playlist rows ----------------------------------------------------------------------


def test_playlist_url():
    lid = "PLRF2ijIQeE2fK3WN9iGN7unZ5ACg-N3yo"
    assert playlist_url(f"https://www.youtube.com/watch?v=abcdefghijk&list={lid}") == \
        f"https://www.youtube.com/playlist?list={lid}"
    assert playlist_url(f"https://www.youtube.com/playlist?list={lid}") == f"https://www.youtube.com/playlist?list={lid}"
    mix = "https://www.youtube.com/watch?v=abc&list=RDabc"
    assert playlist_url(mix) == mix                              # Mixes only exist next to their video
    assert playlist_url("https://www.twitch.tv/x/videos") == "https://www.twitch.tv/x/videos"


def _flat(**kw):
    e = {"_type": "url", "ie_key": "Youtube", "id": "abc", "url": "https://www.youtube.com/watch?v=abc",
         "title": "A video", "duration": 95, "uploader": "Some Artist",
         "thumbnails": [{"url": "https://i.ytimg.com/a/1.jpg", "width": 168},
                        {"url": "https://i.ytimg.com/a/2.jpg", "width": 246},
                        {"url": "https://i.ytimg.com/a/3.jpg", "width": 336}]}
    e.update(kw)
    return e


def test_normalize_entry(tmp_path):
    arch = Archive(tmp_path / "a.txt")
    arch.add("youtube abc")
    row = normalize_entry(_flat(), 3, arch)
    assert row["index"] == 3 and row["url"] == "https://www.youtube.com/watch?v=abc"
    assert row["archive_key"] == "youtube abc" and row["archived"] is True
    assert row["thumbnail_url"] == "https://i.ytimg.com/a/2.jpg"          # the one closest to 240 px
    assert row["duration"] == 95.0 and row["selectable"] and row["status"] == "ok"
    assert normalize_entry(_flat(id="zzz"), 1, arch)["archived"] is False
    # an id-only entry still gets a link
    assert normalize_entry(_flat(url="abc"), 1)["url"] == "https://www.youtube.com/watch?v=abc"


@pytest.mark.parametrize("entry,status,selectable", [
    ({"title": "[Private video]"}, "private", False),
    ({"title": "[Deleted video]"}, "deleted", False),
    ({"availability": "private"}, "private", False),
    ({"availability": "subscriber_only"}, "login", True),
    ({"availability": "needs_auth"}, "login", True),
    ({"live_status": "is_live"}, "live", False),
    ({"live_status": "is_upcoming"}, "upcoming", False),
    ({"url": None, "ie_key": "Twitch", "webpage_url": None}, "nolink", False),
    ({"availability": "public"}, "ok", True),
])
def test_availability(entry, status, selectable):
    got_status, note, got_sel = availability(_flat(**entry))
    assert (got_status, got_sel) == (status, selectable)
    assert bool(note) == (status != "ok")


# --- the batch state machine -----------------------------------------------------------


class FakeJobs:
    """Just enough of JobManager: jobs change only when the test says so."""

    def __init__(self):
        self.jobs: dict[str, Job] = {}
        self.listeners = []
        self.ids = itertools.count(1)
        self.cancelled: list[str] = []

    def add_listener(self, fn):
        self.listeners.append(fn)

    def submit(self, request, title="", platform="", thumbnail=None, batch=None, batch_item=None):
        j = Job(id=f"j{next(self.ids)}", request=dict(request), title=title, platform=platform,
                thumbnail=thumbnail, batch=batch, batch_item=batch_item, status="running")
        self.jobs[j.id] = j
        self._changed(j)
        return j

    def get(self, jid):
        return self.jobs.get(jid)

    def cancel(self, jid):
        j = self.jobs[jid]
        if j.status not in ("queued", "running"):
            return False
        self.cancelled.append(jid)
        j.status = "cancelled"
        self._changed(j)
        return True

    def hide(self, jid):
        self.jobs[jid].hidden = True
        return True

    def _changed(self, j):
        for fn in self.listeners:
            fn(j)

    # test helpers
    def progress(self, jid, pct):
        self.jobs[jid].percent = pct
        self.jobs[jid].label = "Downloading"
        self._changed(self.jobs[jid])

    def finish(self, jid, ok=True, message="This video is private."):
        j = self.jobs[jid]
        if ok:
            j.status, j.path = "done", f"D:\\out\\{jid}.mp4"
        else:
            j.status, j.error = "error", {"code": "private", "message": message, "detail": "", "suggest_update": False}
        self._changed(j)

    def running_for(self, batch, item_id):
        return [j for j in self.jobs.values() if j.batch == batch.id and j.batch_item == item_id
                and j.status == "running"]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def env(tmp_path):
    jobs, clock, events = FakeJobs(), Clock(), []
    settings = {"concurrency": 2, "batch_delay_seconds": 3, "use_archive": True}
    archive = Archive(tmp_path / "archive.txt")
    bm = BatchManager(jobs, events.append, settings, archive, clock=clock, autostart=False)
    return {"jobs": jobs, "clock": clock, "settings": settings, "bm": bm, "archive": archive, "events": events}


def _items(n, platform="tiktok", **kw):
    return [{"url": f"https://www.{platform}.com/v/{i}", "index": i, "title": f"Video {i}", "platform": platform,
             "request": {"preset": "h264", "dest": "D:\\out"}, "archive_key": f"{platform} v{i}", **kw}
            for i in range(1, n + 1)]


def _status(batch):
    return [it.status for it in batch.items]


def test_concurrency_and_delay(env):
    bm, jobs, clock = env["bm"], env["jobs"], env["clock"]
    b = bm.create("List", "multi", "D:\\out", _items(4))
    assert bm.dispatch() == pytest.approx(3.0)          # first starts now, the second waits for the delay
    assert _status(b) == ["running", "waiting", "waiting", "waiting"]
    clock.t += 1
    assert bm.dispatch() == pytest.approx(2.0)
    clock.t += 2
    assert bm.dispatch() is None                        # two running = the concurrency limit
    assert _status(b) == ["running", "running", "waiting", "waiting"]
    jobs.finish(b.items[0].job_ids[0])
    assert b.items[0].status == "done"
    assert bm.dispatch() == pytest.approx(3.0)          # a free slot, but the delay counts from the finish
    clock.t += 3
    bm.dispatch()
    assert _status(b) == ["done", "running", "running", "waiting"]
    # the job request carries the segment and the archive key
    req = jobs.get(b.items[2].job_ids[0]).request
    assert req["start"] is None and req["end"] is None and req["archive_key"] == "tiktok v3"


def test_concurrency_setting_is_live(env):
    bm, clock = env["bm"], env["clock"]
    env["settings"].update({"concurrency": 1, "batch_delay_seconds": 0})
    b = bm.create("List", "multi", "D:\\out", _items(3))
    bm.dispatch()
    assert _status(b).count("running") == 1
    env["settings"]["concurrency"] = 3
    clock.t += 1
    bm.dispatch()
    assert _status(b).count("running") == 3


def test_youtube_parallel_cap(env):
    bm = env["bm"]
    env["settings"].update({"concurrency": 5, "batch_delay_seconds": 0})
    b = bm.create("YT", "playlist", "D:\\out", _items(4, platform="youtube"))
    for _ in range(4):
        bm.dispatch()
    assert _status(b).count("running") == YOUTUBE_MAX_PARALLEL


def test_archive_skip_but_not_custom_trims(env):
    bm, archive = env["bm"], env["archive"]
    archive.add("tiktok v1")
    archive.add("tiktok v2")
    items = _items(3)
    items[1]["custom_trim"] = True                      # the user set in/out: a new clip, don't skip
    items[1]["segments"] = [{"start": 1.0, "end": 3.0}]
    b = bm.create("List", "multi", "D:\\out", items)
    assert _status(b) == ["skipped", "waiting", "waiting"]
    assert "Already downloaded" in b.items[0].reason
    env["settings"]["use_archive"] = False
    b2 = bm.create("List", "multi", "D:\\out", _items(1))
    assert _status(b2) == ["waiting"]


def test_all_skipped_batch_is_done(env):
    env["archive"].add("tiktok v1")
    b = env["bm"].create("List", "multi", "D:\\out", _items(1))
    assert b.status == "done" and b.counts()["skipped"] == 1


def test_pause_batch_stops_new_starts(env):
    bm, jobs, clock = env["bm"], env["jobs"], env["clock"]
    env["settings"]["batch_delay_seconds"] = 0
    b = bm.create("List", "multi", "D:\\out", _items(3))
    bm.dispatch()                                       # 2 running
    assert bm.pause(b.id) and b.status == "paused"
    jobs.finish(b.items[0].job_ids[0])                  # running items finish normally
    clock.t += 10
    bm.dispatch()
    assert _status(b) == ["done", "running", "waiting"]
    assert bm.resume(b.id)
    bm.dispatch()
    assert _status(b) == ["done", "running", "running"]


def test_pause_running_item_requeues_it(env):
    bm, jobs, clock = env["bm"], env["jobs"], env["clock"]
    env["settings"]["batch_delay_seconds"] = 0
    b = bm.create("List", "multi", "D:\\out", _items(1))
    bm.dispatch()
    first = b.items[0].job_ids[0]
    jobs.progress(first, 40)
    assert b.items[0].percent == 40
    assert bm.item_action(b.id, b.items[0].id, "pause")
    assert jobs.cancelled == [first]
    assert b.items[0].status == "paused" and jobs.get(first).hidden     # the stopped attempt leaves the list
    assert b.status == "running"                                         # a paused item keeps the batch open
    clock.t += 1
    bm.dispatch()
    assert b.items[0].status == "paused"                                 # held until resumed
    assert bm.item_action(b.id, b.items[0].id, "resume")
    bm.dispatch()
    assert b.items[0].status == "running" and b.items[0].job_ids[-1] != first
    jobs.finish(b.items[0].job_ids[-1])
    assert b.status == "done"


def test_pause_waiting_item(env):
    bm = env["bm"]
    env["settings"].update({"batch_delay_seconds": 0, "concurrency": 1})
    b = bm.create("List", "multi", "D:\\out", _items(2))
    assert bm.item_action(b.id, b.items[1].id, "pause")
    assert b.items[1].status == "paused"
    assert not bm.item_action(b.id, b.items[1].id, "pause")              # already paused


def test_cancel_batch(env):
    bm, jobs = env["bm"], env["jobs"]
    env["settings"]["batch_delay_seconds"] = 0
    b = bm.create("List", "multi", "D:\\out", _items(4))
    bm.dispatch()
    jobs.finish(b.items[0].job_ids[0])
    bm.dispatch()
    assert bm.cancel(b.id)
    assert b.status == "cancelled"
    assert _status(b) == ["done", "cancelled", "cancelled", "cancelled"]
    assert len(jobs.cancelled) == 2                     # the two running items were stopped
    assert not bm.cancel(b.id)
    bm.dispatch()
    assert all(j.status != "running" for j in jobs.jobs.values())


def test_cancel_one_item(env):
    bm, jobs = env["bm"], env["jobs"]
    env["settings"]["batch_delay_seconds"] = 0
    b = bm.create("List", "multi", "D:\\out", _items(2))
    bm.dispatch()
    assert bm.item_action(b.id, b.items[0].id, "cancel")
    assert b.items[0].status == "cancelled" and b.items[1].status == "running"
    jobs.finish(b.items[1].job_ids[0])
    assert b.status == "done"


def test_failure_reason_retry_and_export(env):
    bm, jobs, clock = env["bm"], env["jobs"], env["clock"]
    env["settings"]["batch_delay_seconds"] = 0
    b = bm.create("My list", "multi", "D:\\out", _items(2))
    bm.dispatch()
    jobs.finish(b.items[0].job_ids[0], ok=False, message="This video is private.")
    jobs.finish(b.items[1].job_ids[0])
    assert b.status == "done" and _status(b) == ["failed", "done"]
    assert b.items[0].reason == "This video is private."
    text = failed_list_text(b)
    assert "https://www.tiktok.com/v/1" in text and "Reason: This video is private." in text
    assert "tiktok.com/v/2" not in text
    old = b.items[0].job_ids[0]
    assert bm.retry_failed(b.id) == 1
    assert b.status == "running" and b.items[0].status == "waiting" and jobs.get(old).hidden
    clock.t += 1
    bm.dispatch()
    jobs.finish(b.items[0].job_ids[-1])
    assert b.status == "done" and _status(b) == ["done", "done"]
    assert not bm.item_action(b.id, b.items[1].id, "retry")            # only failed/cancelled items


def test_segments_one_job_each_and_partial_retry(env):
    bm, jobs = env["bm"], env["jobs"]
    env["settings"]["batch_delay_seconds"] = 0
    items = _items(1)
    items[0]["segments"] = [{"start": 0.0, "end": 5.0}, {"start": 10.0, "end": 12.0}]
    items[0]["custom_trim"] = True
    b = bm.create("List", "multi", "D:\\out", items)
    bm.dispatch()
    it = b.items[0]
    assert len(it.job_ids) == 2
    assert [jobs.get(j).request["start"] for j in it.job_ids] == [0.0, 10.0]
    jobs.progress(it.job_ids[0], 50)
    assert it.percent == 25                              # the average over both segments
    jobs.finish(it.job_ids[0])
    jobs.finish(it.job_ids[1], ok=False)
    assert it.status == "failed" and "1 of 2 segments" in it.reason
    bm.item_action(b.id, it.id, "retry")
    bm.dispatch()
    new = [jobs.get(j) for j in it.job_ids if jobs.get(j).status == "running"]
    assert [j.request["start"] for j in new] == [10.0]   # only the segment that failed runs again
    jobs.finish(new[0].id)
    assert it.status == "done" and len(it.paths) == 2


def test_remove_only_finished(env):
    bm, jobs = env["bm"], env["jobs"]
    env["settings"]["batch_delay_seconds"] = 0
    b = bm.create("List", "multi", "D:\\out", _items(1))
    bm.dispatch()
    assert not bm.remove(b.id)
    jobs.finish(b.items[0].job_ids[0])
    assert bm.remove(b.id) and bm.get(b.id) is None
    assert env["events"][-1] == {"type": "batch_removed", "id": b.id}


def test_events_published(env):
    bm, jobs = env["bm"], env["jobs"]
    env["settings"]["batch_delay_seconds"] = 0
    b = bm.create("List", "multi", "D:\\out", _items(1))
    bm.dispatch()
    jobs.progress(b.items[0].job_ids[0], 10)
    kinds = [e["type"] for e in env["events"]]
    assert kinds[0] == "batch" and "batch_item" in kinds
    item_ev = next(e for e in env["events"] if e["type"] == "batch_item")
    assert item_ev["batch"] == b.id and item_ev["item"]["percent"] == 10
