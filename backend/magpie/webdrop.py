"""
Pictures dragged in from a browser or Discord. They have no file on this computer, so the window
sends either the picture's bytes or its links, and the picture waits in <data>\\tmp\\dropped until
the next start. From there on it is a local file like any other (local.py).

Links are fetched with the Image Ripper's rules (ripper/fetch.py): public addresses only, no
cookies, a size limit. Only what the user dropped is fetched, and it must really be a picture.
"""
from __future__ import annotations

import secrets
import shutil
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import config
from .engine.paths import typed_name
from .ripper import sniff
from .ripper.fetch import BlockedURL, FetchError, fetch

MAX_BYTES = 100 << 20
KINDS = {"png", "jpg", "jpeg", "webp", "gif", "avif", "bmp", "tiff", "heic", "svg"}


class DropError(ValueError):
    """Shown to the user as it is."""


def folder() -> Path:
    return config.TMP_DIR / "dropped"


def is_dropped(path: Path) -> bool:
    return Path(path).is_relative_to(folder())


def clean() -> None:
    shutil.rmtree(folder(), ignore_errors=True)


def store(data: bytes, name: str = "") -> Path:
    """Keep the picture under a safe name with its real extension."""
    kind = sniff.sniff(data)
    if kind not in KINDS:
        raise DropError("That isn't a picture MAGPIE can open.")
    stem = (typed_name(Path(unquote(name)).name) or "")[:80] or "picture"
    to = folder() / secrets.token_hex(6)
    to.mkdir(parents=True)
    path = to / f"{stem}.{'jpg' if kind == 'jpeg' else kind}"
    path.write_bytes(data)
    return path


def fetch_first(urls: list[str]) -> Path:
    """The first link that turns out to be a picture."""
    why = "That isn't a picture MAGPIE can open."
    for url in urls:
        try:
            r = fetch(url, max_bytes=MAX_BYTES)
            return store(r.body, urlparse(r.url).path.rsplit("/", 1)[-1])
        except DropError as e:
            why = str(e)
        except (BlockedURL, FetchError) as e:
            why = f"Couldn't get that picture: {e}"
    raise DropError(why)
