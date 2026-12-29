"""
The download archive: which videos were already downloaded, so a batch can
skip duplicates ("Skip duplicates", setting use_archive) and the playlist view
can hide them ("Hide already downloaded").

The file is data/archive.txt with one line per video, in yt-dlp's own
--download-archive format:

    youtube abcdefghijk
    twitchclips InnocentHyperCoyotePhilosoraptor-bXlc5FqwT6G7vQR4

(extractor key in lower case, a space, the site's video id). A plain text file
rather than an SQLite table: it is easy to read, edit or empty by hand, and the
same file works with the yt-dlp command line (--download-archive data\\archive.txt).

MAGPIE writes a line when a download finishes (a trimmed clip counts too:
the video was downloaded from). Items the user gave their own in/out points in
a batch are never skipped, because asking for a new clip is deliberate.
"""
from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Any

from .. import config

_ID_OK = re.compile(r"^[\w\-.:@~+=]{1,200}$")   # what a sane site id looks like (no spaces/newlines)


def archive_key(extractor: str | None, video_id: str | None) -> str | None:
    """'Youtube', 'abcdefghijk' -> 'youtube abcdefghijk' (None if either is missing or odd)."""
    ex = (extractor or "").strip().lower()
    vid = (video_id or "").strip()
    if not ex or not vid or not re.fullmatch(r"[a-z0-9_:]+", ex) or not _ID_OK.match(vid):
        return None
    return f"{ex} {vid}"


def key_from_info(info: dict[str, Any]) -> str | None:
    """The archive key for a yt-dlp info dict or a flat playlist entry."""
    return archive_key(info.get("extractor_key") or info.get("ie_key"), info.get("id"))


class Archive:
    """Thread-safe set of archive keys backed by the text file (read once, appended to)."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else config.DATA_DIR / "archive.txt"
        self._keys: set[str] | None = None
        self._lock = threading.Lock()

    def _load(self) -> set[str]:
        if self._keys is None:
            keys: set[str] = set()
            try:
                for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
                    parts = line.strip().split()
                    if len(parts) == 2:
                        keys.add(f"{parts[0].lower()} {parts[1]}")
            except FileNotFoundError:
                pass
            self._keys = keys
        return self._keys

    def __contains__(self, key: object) -> bool:
        if not isinstance(key, str) or not key:
            return False
        with self._lock:
            return key in self._load()

    def add(self, key: str | None) -> bool:
        """Record a key (once). Returns True if it was new."""
        if not key:
            return False
        with self._lock:
            keys = self._load()
            if key in keys:
                return False
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8", newline="\n") as f:
                f.write(key + "\n")
            keys.add(key)
            return True

    def __len__(self) -> int:
        with self._lock:
            return len(self._load())

    def lines(self, limit: int = 5000) -> list[str]:
        """The file's lines, newest last (at most `limit`, the newest ones), for the Settings page."""
        with self._lock:
            try:
                text = self.path.read_text(encoding="utf-8", errors="replace")
            except FileNotFoundError:
                return []
        out = [ln.strip() for ln in text.splitlines() if ln.strip()]
        return out[-limit:]

    def clear(self) -> int:
        """
        Empty the archive. The old file is kept once as archive.txt.bak (so a mistaken
        click can be undone by renaming it back). Returns how many entries it had.
        """
        with self._lock:
            n = len(self._load())
            if self.path.exists():
                backup = self.path.with_name(self.path.name + ".bak")
                backup.unlink(missing_ok=True)
                self.path.rename(backup)
            self._keys = set()
            return n
