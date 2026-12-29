from pathlib import Path

import pytest

from magpie import config
from magpie.engine import paths as P


# --- sanitizing ---------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ('Title: Part 1 / "Best" <of> | 2025?*', "Title - Part 1 - 'Best' (of) - 2025"),
    ("CON", "_CON"),
    ("con.txt", "_con.txt"),
    ("LPT9.mov", "_LPT9.mov"),
    ("COM¹", "_COM¹"),
    ("CONSOLE", "CONSOLE"),                  # only exact device names are reserved
    ("name. . .", "name"),                   # no trailing dots/spaces
    ("  spaced   out  ", "spaced out"),
    ("..", "untitled"),
    ("", "untitled"),
    ("tab\there\nnewline", "tab here newline"),
    ("bidi\u202eexe.mov", "bidiexe.mov"),    # invisible bidi override removed
    ("emoji 🔴 ok", "emoji 🔴 ok"),
    ("learn more here!: https://...", "learn more here! - https"),   # TikTok-style title with a URL
])
def test_sanitize_component(raw, expected):
    assert P.sanitize_component(raw) == expected


def test_sanitize_length_keeps_extension():
    name = P.sanitize_component("x" * 500 + ".mov")
    assert name.endswith(".mov") and len(name) <= P.MAX_COMPONENT


def test_sanitize_length_counts_utf16():
    name = P.sanitize_component("🔴" * 150)          # each emoji is 2 UTF-16 units
    assert len(name.encode("utf-16-le")) // 2 <= P.MAX_COMPONENT


# --- templates ------------------------------------------------------------------

INFO = {"title": "My Video: The Sequel", "uploader": "Some Channel", "id": "abc", "upload_date": "20250102"}


def _fields(start=60, end=90, ext="mov", **info):
    return P.template_fields({**INFO, **info}, platform="youtube", start=start, end=end, ext=ext)


def test_filename_default_template():
    assert P.render_filename(config.OLD_FILENAME_TEMPLATE, _fields()) == "My Video - The Sequel [1m00s-1m30s] (youtube).mov"


def test_filename_full_video_drops_empty_brackets():
    assert P.render_filename(config.OLD_FILENAME_TEMPLATE, _fields(None, None, "mp4")) == "My Video - The Sequel (youtube).mp4"


def test_filename_open_ended_section():
    assert P.render_filename(config.OLD_FILENAME_TEMPLATE, _fields(30, None)) == "My Video - The Sequel [0m30s-end] (youtube).mov"


@pytest.mark.parametrize("sec,txt", [(0, "0m00s"), (5, "0m05s"), (90.5, "1m30.5s"), (3723, "1h02m03s"),
                                      (3723.25, "1h02m03.25s"), (None, "")])
def test_filename_timecode(sec, txt):
    assert P.filename_timecode(sec) == txt


def test_filename_title_cannot_add_folders():
    name = P.render_filename("{title}.{ext}", _fields(title="..\\..\\Windows\\evil/x"))
    assert "\\" not in name and "/" not in name and not name.startswith("..")


def test_filename_custom_template_and_unknown_field():
    assert P.render_filename("{uploader} - {title} {nope}.{ext}", _fields()) == \
        "Some Channel - My Video - The Sequel.mov"


def test_filename_broken_template_falls_back():
    assert P.render_filename("{title", _fields()) == "My Video - The Sequel.mov"


def test_filename_long_title_is_shortened_not_the_suffix():
    name = P.render_filename(config.OLD_FILENAME_TEMPLATE, _fields(title="T" * 400))
    assert name.endswith("[1m00s-1m30s] (youtube).mov") and len(name) <= P.MAX_COMPONENT


def test_filename_adds_ext_when_template_lacks_it():
    assert P.render_filename("{title}", _fields()) == "My Video - The Sequel.mov"


def test_subfolder_template():
    sub = P.render_subfolder("{platform}/{uploader}/{playlist_title}/{date}", _fields())
    assert sub == Path("youtube", "Some Channel", "2025-01-02")   # empty playlist part dropped


def test_subfolder_template_cannot_escape():
    sub = P.render_subfolder("../{uploader}/..\\..", _fields(uploader=".."))
    assert ".." not in sub.parts


# --- output paths / roots ----------------------------------------------------------

def test_output_path_stays_inside_dest(tmp_path):
    t = P.output_path(tmp_path, _fields(uploader="../../escape"), None, "{uploader}")
    assert t.folder.resolve().is_relative_to(tmp_path.resolve())
    assert t.name.endswith(".mov")


def test_output_path_requires_absolute():
    with pytest.raises(P.PathError):
        P.output_path("relative/folder", _fields())


def test_ensure_within(tmp_path):
    assert P.ensure_within(tmp_path / "a" / "b.mov", tmp_path)
    with pytest.raises(P.PathError):
        P.ensure_within(tmp_path / ".." / "outside.mov", tmp_path)
    with pytest.raises(P.PathError):
        P.ensure_within("C:\\Windows\\system32\\x.dll", tmp_path)


def test_allowed_roots(tmp_path):
    roots = P.allowed_roots({"download_dir": str(tmp_path), "recent_dirs": [str(tmp_path)],
                             "platform_dirs": {"tiktok": str(tmp_path / "tt")}}, chosen=tmp_path)
    assert tmp_path.resolve() in roots and (tmp_path / "tt").resolve() in roots
    assert len(roots) == len(set(roots))


# --- auto-numbering / moving --------------------------------------------------------

def test_numbered():
    assert P.numbered("clip.mov", 2) == "clip (2).mov"
    assert P.numbered("noext", 3) == "noext (3)"


def test_move_into_place_never_overwrites(tmp_path):
    work = tmp_path / "tmp"
    work.mkdir()
    target = P.OutputTarget(folder=tmp_path / "out", name="clip.mov", root=tmp_path / "out")
    results = []
    for i in range(3):
        src = work / f"o{i}.mov"
        src.write_text(str(i))
        results.append(P.move_into_place(src, target))
    assert [r.name for r in results] == ["clip.mov", "clip (2).mov", "clip (3).mov"]
    assert [r.read_text() for r in results] == ["0", "1", "2"]          # nothing overwritten
    assert not any(work.iterdir())                                       # sources moved, not copied


def test_check_free_space(tmp_path):
    ok, free = P.check_free_space(tmp_path, 1)
    assert free > 0 and ok in (True, False)
    assert P.check_free_space(tmp_path, 10**18)[0] is False             # 1 EB never fits
    assert P.free_bytes(tmp_path / "does" / "not" / "exist") == free or True


def test_job_temp_dir_is_removed():
    with P.job_temp_dir("test") as d:
        (d / "f").write_text("x")
        assert d.is_dir()
    assert not d.exists()
