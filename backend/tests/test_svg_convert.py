"""
The Converter's SVG -> PNG now equals the Image Ripper's.

Cause (proven with a 2400 px logo): the Converter drew the SVG at the
old 1024 px default (a stale running app still sent `svg_width: 1024`), and then sent the
drawing through ffmpeg a second time, where the picture `resize` option also applied. Now:
  * PNG (keeping transparency): the window's drawing is saved as it is (plan mode "copy"),
    exactly like the Ripper does;
  * other targets: converted from the drawing with no resize and full 4:4:4 JPG colour.

These tests run against the real server + REAL worker (fixtures from test_ripper_server).
"""
from __future__ import annotations

import pytest

from ripper_site import png
from test_ripper_server import (allow_local, api, scanned, server, session, site,  # noqa: F401  (fixtures)
                                wait_job)

from magpie.engine import convert
from magpie.engine.convert import summarize
from magpie.engine.tools import find_tools

TOOLS = find_tools(None, None)
pytestmark = pytest.mark.skipif(not (TOOLS.ffmpeg and TOOLS.ffprobe), reason="FFmpeg not found")


# --- pure planner ----------------------------------------------------------------------------


def _svg_plan(target="png", **opts):
    info = summarize({"format": {"format_name": "svg_pipe"}}, "logo.svg", 5000, (2400, 395))
    return info, convert.plan(info, target, opts)


def _raster_info(w=2400, h=395):
    return summarize({"format": {"format_name": "png_pipe"},
                      "streams": [{"index": 0, "codec_type": "video", "codec_name": "png", "width": w, "height": h,
                                   "pix_fmt": "rgba"}]}, "logo-2400.png", 60000)


def test_svg_png_uses_the_drawing_as_is():
    _, p = _svg_plan()
    assert p.raster_width == 2400 and (p.width, p.height) == (2400, 395)
    rp = convert.plan_from_raster(p, _raster_info(), "png", {"keep_alpha": True})
    assert rp.ok and rp.mode == "copy" and rp.args == [] and rp.ext == "png"
    assert rp.raster_width == 2400 and (rp.width, rp.height) == (2400, 395)


def test_svg_resize_option_never_shrinks_the_drawing():
    """The picture resize option (here: fit 1000 px) must not touch an SVG's drawing."""
    opts = {"keep_alpha": True, "resize": {"mode": "fit", "width": 1000}}
    _, p = _svg_plan(**opts)
    assert (p.width, p.height) == (2400, 395)
    for target in ("png", "jpg", "webp", "tiff"):
        rp = convert.plan_from_raster(p, _raster_info(), target, opts)
        assert rp.ok and "scale=" not in " ".join(rp.args), target
        assert (rp.width, rp.height) == (2400, 395)


def test_svg_jpg_keeps_full_colour():
    """An SVG's sharp edges smear at 4:2:0: a JPG made from the drawing is always 4:4:4."""
    opts = {"quality": 80, "keep_alpha": True}
    _, p = _svg_plan("jpg", **opts)
    rp = convert.plan_from_raster(p, _raster_info(), "jpg", opts)
    assert "yuvj444p" in " ".join(rp.args)
    # an ordinary picture at the same quality stays 4:2:0 (unchanged behaviour)
    assert "yuvj420p" in " ".join(convert.plan(_raster_info(), "jpg", opts).args)


def test_svg_png_without_transparency_goes_through_ffmpeg():
    opts = {"keep_alpha": False, "background": "#000000"}
    _, p = _svg_plan(**opts)
    rp = convert.plan_from_raster(p, _raster_info(), "png", opts)
    assert rp.mode != "copy" and "drawbox" in " ".join(rp.args)


def test_full_chroma_cannot_come_from_the_page():
    assert "full_chroma" not in convert.clean_options("image", {"full_chroma": True})


# --- Converter == Ripper, through the real server and worker ----------------------------------


def test_converter_svg_png_equals_ripper_svg_png(server, session, scanned, tmp_path):  # noqa: F811
    drawing = png(1024, 1024, (40, 120, 230))                   # what the window's canvas drew
    # Image Ripper: the scanned page's inline 24 px SVG, drawn at 1024 and saved as PNG.
    svg = next(i for i in scanned["images"] if i["source"] == "svg")
    rip_dir = tmp_path / "ripper"
    rip_dir.mkdir()
    assert api(server, session, f"/api/ripper/raster/{svg['id']}?w=1024", raw=drawing)[0] == 200
    status, r = api(server, session, "/api/ripper/download",
                    {"scan_id": scanned["id"], "ids": [svg["id"]], "save_as": "png", "dest_mode": "folder",
                     "dest": str(rip_dir)})
    assert status == 200, r
    assert wait_job(server, session, r["job"]["id"])["status"] == "done"
    (rip_out,) = list(rip_dir.iterdir())

    # Converter: a local SVG of the same size, same drawing width, PNG target.
    local_svg = tmp_path / "icon.svg"
    local_svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24">'
                         '<circle cx="12" cy="12" r="10" fill="red"/></svg>', encoding="utf-8")
    status, r = api(server, session, "/api/local/probe", {"paths": [str(local_svg)]})
    fid = r["files"][0]["id"]
    item = {"file_id": fid, "target": "png", "options": {"resize": {"mode": "fit", "width": 300}}}
    pl = api(server, session, "/api/convert/plan", {"items": [item]})[1]["plans"][0]["plan"]
    assert pl["raster_width"] == 1024 and (pl["width"], pl["height"]) == (1024, 1024)
    assert api(server, session, f"/api/local/{fid}/raster", raw=drawing)[0] == 200
    pl = api(server, session, "/api/convert/plan", {"items": [item]})[1]["plans"][0]["plan"]
    assert pl["mode"] == "copy"
    status, r = api(server, session, "/api/convert", {"items": [item]})
    assert status == 200, r
    job = wait_job(server, session, r["jobs"][0]["id"])
    assert job["status"] == "done", job
    conv_out = tmp_path / "icon.png"
    assert job["path"] == str(conv_out)

    assert conv_out.read_bytes() == rip_out.read_bytes() == drawing


def test_converter_svg_to_jpg_keeps_the_drawing_size(server, session, tmp_path):  # noqa: F811
    local_svg = tmp_path / "wide.svg"
    local_svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="2400" height="400">'
                         '<rect width="2400" height="400" fill="#3a7"/></svg>', encoding="utf-8")
    fid = api(server, session, "/api/local/probe", {"paths": [str(local_svg)]})[1]["files"][0]["id"]
    item = {"file_id": fid, "target": "jpg", "options": {"quality": 80, "resize": {"mode": "fit", "width": 500}}}
    assert api(server, session, f"/api/local/{fid}/raster", raw=png(2400, 400, (50, 170, 120)))[0] == 200
    status, r = api(server, session, "/api/convert", {"items": [item]})
    assert status == 200, r
    job = wait_job(server, session, r["jobs"][0]["id"])
    assert job["status"] == "done", job
    from magpie.ripper import sniff
    assert sniff.dimensions("jpg", (tmp_path / "wide.jpg").read_bytes()) == (2400, 400)


# --- the native pickers answer { path } (the Ripper read `folder`; frontend/tests/pickers.test.ts) ----


def test_pickers_answer_with_path(server, session, monkeypatch, tmp_path):  # noqa: F811
    from magpie import desktop
    assert api(server, session, "/api/pick-folder", {})[0] == 409          # no window: refused plainly
    monkeypatch.setattr(desktop, "window", object())
    chosen = {"folder": str(tmp_path), "file": str(tmp_path / "cookies.txt")}
    monkeypatch.setattr(desktop, "pick_folder", lambda start: chosen["folder"])
    monkeypatch.setattr(desktop, "pick_file", lambda start, types: chosen["file"])
    assert api(server, session, "/api/pick-folder", {"start": str(tmp_path)}) == (200, {"path": str(tmp_path)})
    assert api(server, session, "/api/pick-cookie-file", {}) == (200, {"path": chosen["file"]})
    chosen.update(folder=None, file=None)                                   # the user pressed Cancel
    assert api(server, session, "/api/pick-folder", {}) == (200, {"path": None})
    assert api(server, session, "/api/pick-cookie-file", {}) == (200, {"path": None})


# --- Settings "Start on" (Home screen) -------------------------------------------------------------


def test_start_on_setting(server, session):  # noqa: F811
    status, r = api(server, session, "/api/state")
    assert status == 200 and r["settings"]["start_on"] == "home"          # Home is the default
    assert api(server, session, "/api/settings", {"start_on": "last"})[1]["settings"]["start_on"] == "last"
    for bad in ("downloader", "", None, 1, ["home"]):
        assert api(server, session, "/api/settings", {"start_on": bad})[0] == 400, bad
    assert api(server, session, "/api/settings", {"start_on": "home"})[1]["settings"]["start_on"] == "home"


def test_start_on_is_in_the_debug_log_settings():
    from magpie.diagnostics import SAFE_SETTINGS
    assert "start_on" in SAFE_SETTINGS


def test_state_reports_the_engine_version(server, session):  # noqa: F811
    import importlib.metadata as m
    status, r = api(server, session, "/api/state")
    assert status == 200 and r["engine"] == m.version("yt-dlp")
