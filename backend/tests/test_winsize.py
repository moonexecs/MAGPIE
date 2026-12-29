"""Window size/position on start (winsize.fit): 1280x720 default, never spilling onto another monitor."""
from magpie import winsize

AREA = (0, 0, 1920, 1040)            # a 1080p screen minus a 40 px taskbar


def test_default_is_1280x720_centred():
    assert winsize.fit({}, AREA) == (1280, 720, 320, 160)


def test_maximized_sized_geometry_falls_back_to_default():
    # What Windows reports for a maximized window, saved as if it were a normal size (the bug).
    saved = {"width": 1936, "height": 1048, "x": -8, "y": -8, "maximized": False}
    assert winsize.fit(saved, AREA) == (1280, 720, 320, 160)


def test_remembered_size_and_spot_are_kept_when_they_fit():
    saved = {"width": 1500, "height": 900, "x": 100, "y": 50}
    assert winsize.fit(saved, AREA) == (1500, 900, 100, 50)


def test_remembered_spot_hanging_off_the_monitor_is_recentred():
    saved = {"width": 1500, "height": 900, "x": 800, "y": 50}      # right edge at 2300 > 1920
    assert winsize.fit(saved, AREA) == (1500, 900, 210, 70)


def test_second_monitor_area_is_respected():
    area = (1920, 0, 3840, 1040)
    assert winsize.fit({"x": 2000, "y": 10}, area) == (1280, 720, 2240, 160)


def test_small_screen_never_bigger_than_it():
    w, h, x, y = winsize.fit({}, (0, 0, 1024, 700))
    assert w <= 1024 and h <= 700 and x >= 0 and y >= 0


def test_no_screen_info_lets_pywebview_centre():
    assert winsize.fit({}, None) == (1280, 720, None, None)
