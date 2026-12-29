"""
Touch Up's server side (the pixels are edited in the window; frontend/tests/touchup.test.ts).

  * /api/touchup/save: PNG body checked (magic, IHDR, size), one job (tool "touchup") with the REAL
    worker: PNG copied byte for byte, WebP/JPG through FFmpeg, never overwrites, the upload's temp
    folder removed; "next to the original" comes from the registered file, pasted pictures go to
    <download>\\Images\\Edited.
  * /api/touchup/decode/<id>: a TIFF the window can't show comes back as a PNG.
  * History row (tool touchup) + Edit again; settings validation.
"""
from __future__ import annotations

import pytest

from ripper_site import png
from test_ripper_server import api, server, session, wait_job  # noqa: F401  (fixtures)

from magpie import touchup
from magpie.engine.tools import find_tools, run
from magpie.ripper import sniff

TOOLS = find_tools(None, None)
pytestmark = pytest.mark.skipif(not (TOOLS.ffmpeg and TOOLS.ffprobe), reason="FFmpeg not found")


def _open(server, session, path):
    status, r = api(server, session, "/api/local/probe", {"paths": [str(path)]})
    assert status == 200 and r["files"], r
    return r["files"][0]["id"]


def _save(server, session, data, **q):
    query = "&".join(f"{k}={v}" for k, v in q.items())
    return api(server, session, f"/api/touchup/save?{query}", raw=data)


# --- units ------------------------------------------------------------------------------------------


def test_output_names():
    assert touchup.output_name("AMD logo.jpg", "png") == "AMD logo (edited).png"
    assert touchup.output_name(None, "webp") == "pasted image (edited).webp"
    assert touchup.output_name("a:b?.png", "jpg").endswith("(edited).jpg")


def test_clean_options_refuses_bad_values():
    assert touchup.clean_options({})["format"] == "png"
    for bad in ({"format": "gif"}, {"quality": "0"}, {"quality": "x"}, {"background": "red"},
                {"background": "#12345"}):
        with pytest.raises(touchup.SaveError):
            touchup.clean_options(bad)


def test_needs_decode():
    assert touchup.needs_decode("photo.HEIC") and touchup.needs_decode("scan.tiff")
    assert not touchup.needs_decode("logo.png") and not touchup.needs_decode("a.webp")


# --- save route -------------------------------------------------------------------------------------


def test_save_png_next_to_the_original_never_overwrites(server, session, tmp_path):  # noqa: F811
    src = tmp_path / "AMD logo.png"
    src.write_bytes(png(64, 32, (200, 0, 0)))
    fid = _open(server, session, src)
    drawing = png(64, 32, (255, 255, 255), salt=7)
    paths = []
    for _ in range(2):
        status, r = _save(server, session, drawing, file_id=fid)
        assert status == 200, r
        assert r["dest"] == str(tmp_path) and r["job"]["tool"] == "touchup"
        job = wait_job(server, session, r["job"]["id"])
        assert job["status"] == "done", job
        paths.append(job["path"])
    assert paths == [str(tmp_path / "AMD logo (edited).png"), str(tmp_path / "AMD logo (edited) (2).png")]
    for p in paths:
        assert open(p, "rb").read() == drawing                     # the window's drawing, as it is
    assert src.read_bytes() == png(64, 32, (200, 0, 0))            # the original is never touched
    assert not list(server["tmp"].joinpath("tmp").glob("job-touchup-*"))   # upload removed


def test_save_webp_and_jpg_through_ffmpeg(server, session, tmp_path):  # noqa: F811
    out = tmp_path / "out"
    out.mkdir()
    drawing = png(80, 40, (10, 120, 240))
    for fmt, extra in (("webp", {"lossless": "1"}), ("jpg", {"quality": "85", "background": "%23000000"})):
        status, r = _save(server, session, drawing, format=fmt, dest_mode="folder", dest=str(out), **extra)
        assert status == 200, r
        job = wait_job(server, session, r["job"]["id"])
        assert job["status"] == "done", job
        data = open(job["path"], "rb").read()
        assert sniff.sniff(data) == fmt and sniff.dimensions(fmt, data) == (80, 40)
        assert job["path"].endswith(f"pasted image (edited).{fmt}")


def test_pasted_picture_goes_to_images_edited(server, session):  # noqa: F811
    status, r = _save(server, session, png(10, 10))
    assert status == 200, r
    job = wait_job(server, session, r["job"]["id"])
    assert job["status"] == "done", job
    expected = server["tmp"] / "Downloads" / "Images" / "Edited"
    assert r["dest"] == str(expected) and job["path"].startswith(str(expected))


def test_pasted_picture_keeps_a_given_name(server, session):  # noqa: F811
    # the Image Ripper's Edit button opens a picture with no file behind it, but with its own name
    status, r = _save(server, session, png(10, 10), name="hero%20banner.jpg")
    assert status == 200, r
    assert r["name"] == "hero banner (edited).png"
    status, r = _save(server, session, png(10, 10), name="..%5C..%5Cevil%3A.png")
    assert status == 200, r
    assert "\\" not in r["name"] and ":" not in r["name"] and r["name"].endswith("(edited).png")
    assert wait_job(server, session, r["job"]["id"])["status"] == "done"


def test_save_refusals(server, session, tmp_path):  # noqa: F811
    good = png(8, 8)
    assert _save(server, session, b"GIF89a not a png")[0] == 400
    assert _save(server, session, good[:20])[0] == 400                          # no full IHDR
    assert _save(server, session, good, file_id="nope")[0] == 404              # unknown file id
    assert _save(server, session, good, format="gif")[0] == 400
    assert _save(server, session, good, dest_mode="folder", dest="relative\\x")[0] == 400
    assert _save(server, session, good, dest_mode="folder", dest="\\\\server\\share")[0] == 400
    assert api(server, session, "/api/touchup/save", raw=good, ctype="image/jpeg")[0] == 415
    huge = png(8, 8)[:16] + (20000).to_bytes(4, "big") + (8).to_bytes(4, "big") + png(8, 8)[24:]
    assert _save(server, session, huge)[0] == 400                               # over 16384 px


def test_save_too_big_is_refused(server, session, monkeypatch):  # noqa: F811
    monkeypatch.setattr(touchup, "MAX_SAVE_BYTES", 1000)
    assert _save(server, session, png(8, 8) + b"\0" * 2000)[0] == 413


def test_save_needs_session_token(server):  # noqa: F811
    import http.client
    c = http.client.HTTPConnection("127.0.0.1", server["port"], timeout=15)
    c.request("POST", "/api/touchup/save", body=png(4, 4),
              headers={"Host": f"127.0.0.1:{server['port']}", "Content-Type": "image/png"})
    assert c.getresponse().status in (401, 403)
    c.close()


# --- decode route -----------------------------------------------------------------------------------


def test_decode_tiff_to_png(server, session, tmp_path):  # noqa: F811
    src = tmp_path / "scan.tiff"
    r = run([TOOLS.ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=red:s=48x24",
             "-frames:v", "1", "-pix_fmt", "rgb24", str(src)])
    assert r.returncode == 0, r.stderr
    fid = _open(server, session, src)
    import http.client
    c = http.client.HTTPConnection("127.0.0.1", server["port"], timeout=30)
    c.request("POST", f"/api/touchup/decode/{fid}", body=b"",
              headers={"Host": f"127.0.0.1:{server['port']}", **session["api"]})
    resp = c.getresponse()
    data = resp.read()
    c.close()
    assert resp.status == 200 and resp.getheader("content-type") == "image/png"
    assert sniff.dimensions("png", data) == (48, 24)
    assert api(server, session, "/api/touchup/decode/unknown", {})[0] == 404


# --- history + settings -----------------------------------------------------------------------------


def test_history_row_and_edit_again(server, session, tmp_path):  # noqa: F811
    src = tmp_path / "logo.png"
    src.write_bytes(png(16, 16))
    fid = _open(server, session, src)
    status, r = _save(server, session, png(16, 16, (1, 2, 3)), file_id=fid, format="png")
    job = wait_job(server, session, r["job"]["id"])
    assert job["status"] == "done"
    status, h = api(server, session, "/api/history?tool=touchup")
    entry = next(e for e in h["entries"] if e["id"] == job["id"])
    assert entry["tool"] == "touchup" and entry["url"] == str(src) and entry["preset"] == "png"
    assert entry["exists"] is True
    status, again = api(server, session, f"/api/history/downloads/{entry['id']}/reedit", {})
    assert status == 200 and again["file"]["name"] == "logo.png"
    # a pasted picture has no original to reopen
    status, r = _save(server, session, png(4, 4))
    pasted = wait_job(server, session, r["job"]["id"])
    status, h = api(server, session, "/api/history?tool=touchup")
    row = next(e for e in h["entries"] if e["id"] == pasted["id"])
    assert row["url"] == "" and row["exists"] is True          # never the temporary upload
    assert api(server, session, f"/api/history/downloads/{pasted['id']}/reedit", {})[0] == 404
    # Edit again only for Touch Up rows
    other = next((e for e in h["entries"] if e["tool"] != "touchup"), None)
    if other:
        assert api(server, session, f"/api/history/downloads/{other['id']}/reedit", {})[0] == 400


def test_old_pasted_rows_lose_their_temporary_path(tmp_path):
    """Rows written before 0.17.0 pointed at the deleted upload, so "Edit again" couldn't work."""
    from magpie.history import History
    db = tmp_path / "h.db"
    h = History(db)
    rows = {"p": r"C:\data\tmp\job-touchup-0a1b\upload.png", "f": r"D:\Logos\upload.png"}
    for eid, url in rows.items():
        h._db.execute("INSERT INTO downloads (id, created, status, url, tool) VALUES (?, 1, 'done', ?, 'touchup')", (eid, url))
    h.close()
    h = History(db)
    assert h.download("p")["url"] == "" and h.download("f")["url"] == rows["f"]
    h.close()


def test_touchup_settings(server, session, tmp_path):  # noqa: F811
    status, r = api(server, session, "/api/state")
    assert r["settings"]["touchup"]["format"] == "png" and r["settings"]["touchup"]["view_bg"] == "checker"
    good = {"format": "webp", "quality": 80, "dest_mode": "folder", "dest": str(tmp_path), "view_bg": "black",
            "tolerance": 30}
    status, r = api(server, session, "/api/settings", {"touchup": good})
    assert status == 200 and r["settings"]["touchup"]["format"] == "webp"
    assert r["settings"]["touchup"]["wand_tolerance"] == 20                   # defaults filled in
    assert (r["settings"]["touchup"]["color"], r["settings"]["touchup"]["color2"]) == ("#000000", "#ffffff")
    status, r = api(server, session, "/api/settings",
                    {"touchup": {"color": "#FF8800", "color2": "#010203", "recent_colors": ["#FF8800", "#ff8800", "#00ff00"]}})
    assert status == 200 and r["settings"]["touchup"]["color"] == "#ff8800"
    assert r["settings"]["touchup"]["recent_colors"] == ["#ff8800", "#00ff00"]
    assert api(server, session, "/api/state")[1]["settings"]["touchup"]["color2"] == "#010203"
    for bad in ({"format": "gif"}, {"quality": 0}, {"view_bg": "pink"}, {"jpg_background": "white"},
                {"dest": "relative"}, {"tolerance": 101}, "png", {"color": "red"}, {"color2": None}, {"color": "#fff"},
                {"recent_colors": "#ffffff"}, {"recent_colors": ["#ffffff", 5]}, {"recent_colors": ["#ffffff"] * 11}):
        assert api(server, session, "/api/settings", {"touchup": bad})[0] == 400, bad
    assert api(server, session, "/api/settings", {"last_tab": "touchup"})[0] == 200


def test_copy_image_puts_a_png_on_the_clipboard(server, session):  # noqa: F811
    import struct
    import zlib
    from magpie import desktop
    w, h = 3, 2
    rgba = bytes([255, 0, 0, 255, 0, 255, 0, 128, 0, 0, 255, 0] * 2)
    assert api(server, session, f"/api/touchup/copy?w={w}&h={h}", raw=rgba[:-1], ctype="application/octet-stream")[0] == 400
    assert api(server, session, f"/api/touchup/copy?w={w}&h={h}", raw=rgba, ctype="image/png")[0] == 415
    assert api(server, session, "/api/touchup/copy?w=99999&h=1", raw=rgba, ctype="application/octet-stream")[0] == 400
    status, r = api(server, session, f"/api/touchup/copy?w={w}&h={h}", raw=rgba, ctype="application/octet-stream")
    assert status == 200, r
    png_data = desktop.clipboard_png()
    assert png_data and png_data.startswith(b"\x89PNG")
    assert struct.unpack(">II", png_data[16:24]) == (w, h)
    idat = png_data[png_data.index(b"IDAT") + 4:png_data.index(b"IEND") - 8]
    raw = zlib.decompress(idat)
    assert raw[1:13] == rgba[:12]                                   # row 1 after its filter byte, alpha kept
    dib = desktop.dibv5_bytes(rgba, w, h)
    assert len(dib) == 124 + w * h * 4 and dib[124:128] == bytes([0, 0, 255, 255])   # BGRA, bottom-up
