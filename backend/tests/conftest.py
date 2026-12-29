"""Shared test setup: the tests never talk to PyPI (the engine-update check is stubbed), and
they never touch the real data folder (%LOCALAPPDATA%\\MAGPIE): MAGPIE_DATA_DIR points at a
throw-away folder before magpie.config is imported. To run parts of the suite at the same
time, give each pytest its own MAGPIE_TEST_SHARD (any short word), so they don't share a folder."""
from __future__ import annotations

import os
from pathlib import Path

os.environ["MAGPIE_DATA_DIR"] = str(Path(__file__).resolve().parents[2] / "test-output" /
                                    ("pytest-data" + os.environ.get("MAGPIE_TEST_SHARD", "")))

import pytest  # noqa: E402


def _no_pypi(*_a, **_k):
    raise OSError("tests don't contact PyPI")


@pytest.fixture(scope="session", autouse=True)
def no_update_network():
    from magpie import app_update, updater
    mp = pytest.MonkeyPatch()
    mp.setattr(app_update, "fetch_latest", _no_pypi)
    mp.setattr(updater, "fetch_pypi", _no_pypi)
    mp.setattr(updater, "installed_version", lambda python=None: "2026.12.12")
    yield
    mp.undo()
