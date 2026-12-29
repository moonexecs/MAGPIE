"""
Refresh backend/magpie/design/google_fonts.json (the Design Ripper).

A DEVELOPER task, run by hand: MAGPIE itself never looks a font up while it runs.
It fetches Google's own family list once, keeps only what the Design Ripper needs
(family, category, weights, italic), and writes it sorted with a small header.

    .venv\\Scripts\\python.exe scripts\\update_google_fonts.py            # fetch + write
    .venv\\Scripts\\python.exe scripts\\update_google_fonts.py --from x.json   # from a saved copy

Source: https://fonts.google.com/metadata/fonts (one JSON file, no API key). It isn't a
documented API: if its shape changes, parse() fails loudly instead of writing a bad list.
Fallback source if it ever goes away: the official github.com/google/fonts repository
(the METADATA.pb files under ofl/, apache/ and ufl/).
Review the diff like code, then commit the JSON.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import sys
import urllib.request
from pathlib import Path
from typing import Any

SOURCE = "https://fonts.google.com/metadata/fonts"
OUT = Path(__file__).resolve().parent.parent / "backend" / "magpie" / "design" / "google_fonts.json"
CATEGORIES = {"serif", "sans-serif", "display", "handwriting", "monospace"}
MIN_FAMILIES = 1000            # Google has ~1,900; far fewer means the file isn't what we think


class ShapeError(ValueError):
    """The downloaded file doesn't look like Google's family list."""


def parse(text: str) -> list[dict[str, Any]]:
    """Google's metadata text -> [{family, category, weights, italic}], sorted by family. Raises ShapeError."""
    text = text.lstrip()
    if text.startswith(")]}'"):                       # Google's anti-JSON-hijacking prefix
        text = text[4:].lstrip()
    try:
        data = json.loads(text)
    except ValueError as e:
        raise ShapeError(f"not JSON ({e})") from None
    fams = data.get("familyMetadataList") if isinstance(data, dict) else None
    if not isinstance(fams, list):
        raise ShapeError("no familyMetadataList")
    out: dict[str, dict[str, Any]] = {}
    for f in fams:
        if not isinstance(f, dict):
            raise ShapeError("a family entry isn't an object")
        name, cat, fonts = f.get("family"), f.get("category"), f.get("fonts")
        if not isinstance(name, str) or not name.strip():
            raise ShapeError("a family has no name")
        if not isinstance(fonts, dict) or not fonts:
            raise ShapeError(f"{name}: no fonts")
        cat = str(cat or "").strip().lower().replace(" ", "-")
        if cat not in CATEGORIES:
            raise ShapeError(f"{name}: unknown category {f.get('category')!r}")
        weights: set[int] = set()
        italic = False
        for key in fonts:                             # "400", "700i", ...
            k = str(key)
            if k.endswith("i"):
                italic, k = True, k[:-1]
            if not k.isdigit() or not 1 <= int(k) <= 1000:
                raise ShapeError(f"{name}: odd style key {key!r}")
            weights.add(int(k))
        for ax in f.get("axes") or []:                # a variable font: every weight in its range
            if isinstance(ax, dict) and ax.get("tag") == "wght":
                lo, hi = ax.get("min"), ax.get("max")
                if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
                    weights.update(w for w in range(100, 1000, 100) if lo <= w <= hi)
        out[name.strip()] = {"family": name.strip(), "category": cat, "weights": sorted(weights), "italic": italic}
    if len(out) < MIN_FAMILIES:
        raise ShapeError(f"only {len(out)} families (expected over {MIN_FAMILIES})")
    return sorted(out.values(), key=lambda x: x["family"].lower())


def document(families: list[dict[str, Any]], date: str | None = None) -> dict[str, Any]:
    return {"source": SOURCE, "date": date or _dt.date.today().isoformat(), "count": len(families),
            "families": families}


def dumps(doc: dict[str, Any]) -> str:
    """One family per line, so a refresh shows up as a readable diff."""
    head = {k: v for k, v in doc.items() if k != "families"}
    lines = [json.dumps(f, ensure_ascii=False, separators=(",", ":")) for f in doc["families"]]
    body = ",\n".join(lines)
    return json.dumps(head, ensure_ascii=False)[:-1] + ', "families": [\n' + body + "\n]}\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("--from", dest="src", help="read a saved copy instead of fetching")
    args = ap.parse_args()
    if args.src:
        text = Path(args.src).read_text(encoding="utf-8")
    else:
        print(f"Fetching {SOURCE} ...")
        req = urllib.request.Request(SOURCE, headers={"User-Agent": "MAGPIE-build (update_google_fonts.py)"})
        with urllib.request.urlopen(req, timeout=60) as r:          # https, certificate checked
            text = r.read(50 * 1024 * 1024).decode("utf-8")
    try:
        fams = parse(text)
    except ShapeError as e:
        print(f"Refusing to write: the file doesn't look like Google's family list ({e}).", file=sys.stderr)
        return 1
    OUT.write_text(dumps(document(fams)), encoding="utf-8")
    print(f"Wrote {len(fams)} families to {OUT} ({OUT.stat().st_size // 1024} KB).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
