"""
The window's selection logic (frontend/src/selection.ts: typed ranges like
"1-5, 8, 12-20", Shift-click ranges, select all/none/invert, title/duration
filters, "hide already downloaded") is tested with Node's built-in test
runner, which runs TypeScript directly (Node 22.18+ / 24 strip the types; no
extra packages). This runs those tests as part of pytest.
"""
from __future__ import annotations

import shutil
import subprocess

import pytest

from magpie import config

NODE = shutil.which("node")
TESTS = config.ROOT / "frontend" / "tests"


@pytest.mark.skipif(not NODE, reason="Node.js not found")
@pytest.mark.parametrize("name", sorted(p.name for p in TESTS.glob("*.test.ts")))
def test_frontend_logic(name):
    r = subprocess.run([NODE, "--test", str(TESTS / name)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120, cwd=str(config.ROOT))
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert "# fail 0" in r.stdout or "fail 0" in r.stdout
