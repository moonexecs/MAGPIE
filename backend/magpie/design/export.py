"""
Design Ripper exports, written with the standard library:

  palette.ase    Adobe Swatch Exchange (Photoshop, Illustrator, InDesign): one group per
                 role, RGB float entries. The binary layout, by hand:
                   "ASEF" · u16 1 · u16 0 · u32 block count
                   block = u16 type (0xC001 group start, 0x0001 colour, 0xC002 group end) · u32 length · body
                   name  = u16 length in UTF-16 units incl. the final 0 · UTF-16BE text · 0x0000
                   colour body = name · "RGB " · 3 × f32 (0-1) · u16 type (2 = normal)
  palette.gpl    GIMP palette (also read by Krita and Inkscape)
  palette.css    :root { --color-…; --font-…; --text-… } (colours, fonts, the type scale)
  design.json    the whole report
  summary.txt    plain text ("Copy all as text" uses the same words)
All big-endian, as Adobe's readers expect.
"""
from __future__ import annotations

import json
import re
import struct
import time
from typing import Any

from . import color as C

FORMATS = ("ase", "gpl", "css", "json", "png", "txt")
FILE_NAMES = {"ase": "palette.ase", "gpl": "palette.gpl", "css": "palette.css", "json": "design.json",
              "png": "palette.png", "txt": "summary.txt"}
ROLE_TITLES = {"background": "Background", "surface": "Surfaces", "text": "Text", "muted text": "Muted text",
               "accent": "Accents", "border": "Borders", "other": "Other"}


def export_colors(report: dict[str, Any]) -> list[dict[str, Any]]:
    """The colours worth exporting: the main palette (or every colour in use if that is short)."""
    rows = report.get("palette", {}).get("colors", [])
    main = [c for c in rows if c.get("main")]
    if len(main) < 3:
        main = [c for c in rows if c.get("in_use")][:24]
    return main


def named_colors(report: dict[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    """[(role title, variable-style name, colour row)]: background, text, text-muted-2, accent-1 ..."""
    out = []
    count: dict[str, int] = {}
    rows = export_colors(report)
    totals = {r: sum(1 for c in rows if c["role"] == r) for r in ROLE_TITLES}
    for c in rows:
        role = c["role"] if c["role"] in ROLE_TITLES else "other"
        count[role] = count.get(role, 0) + 1
        base = role.replace(" ", "-")
        name = base if totals[role] == 1 else f"{base}-{count[role]}"
        out.append((ROLE_TITLES[role], name, c))
    for i, c in enumerate(report.get("palette", {}).get("images", {}).get("logo", []), 1):
        out.append(("Logo", f"logo-{i}", c))
    return out


def _rgb01(hex_: str) -> tuple[float, float, float]:
    c = C.parse_color(hex_) or C.RGBA(0, 0, 0)
    return c.r / 255, c.g / 255, c.b / 255


def _ase_name(text: str) -> bytes:
    raw = text[:200].encode("utf-16-be") + b"\x00\x00"
    return struct.pack(">H", len(raw) // 2) + raw


def ase(report: dict[str, Any], title: str = "") -> bytes:
    blocks: list[bytes] = []

    def block(kind: int, body: bytes) -> None:
        blocks.append(struct.pack(">HI", kind, len(body)) + body)

    groups: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for group, name, c in named_colors(report):
        groups.setdefault(group, []).append((name, c))
    for group, items in groups.items():
        block(0xC001, _ase_name(f"{title} {group}".strip()))
        for name, c in items:
            r, g, b = _rgb01(c["hex"])
            block(0x0001, _ase_name(f"{name} {c['hex'][:7]}") + b"RGB " + struct.pack(">fffH", r, g, b, 2))
        block(0xC002, b"")
    return b"ASEF" + struct.pack(">HHI", 1, 0, len(blocks)) + b"".join(blocks)


def read_ase(data: bytes) -> list[tuple[str, Any]]:
    """A small ASE reader (tests and checks): [("group", name) | ("color", (name, (r, g, b))) | ("end", None)]."""
    if data[:4] != b"ASEF":
        raise ValueError("not an ASE file")
    _maj, _min, n = struct.unpack_from(">HHI", data, 4)
    pos, out = 12, []
    for _ in range(n):
        kind, length = struct.unpack_from(">HI", data, pos)
        body = data[pos + 6:pos + 6 + length]
        pos += 6 + length
        if kind == 0xC002:
            out.append(("end", None))
            continue
        nlen = struct.unpack_from(">H", body, 0)[0]
        name = body[2:2 + 2 * nlen].decode("utf-16-be").rstrip("\x00")
        if kind == 0xC001:
            out.append(("group", name))
        else:
            rest = body[2 + 2 * nlen:]
            model = rest[:4]
            if model != b"RGB ":
                raise ValueError("unexpected colour model")
            r, g, b, _t = struct.unpack_from(">fffH", rest, 4)
            out.append(("color", (name, (r, g, b))))
    if pos != len(data):
        raise ValueError("trailing bytes")
    return out


def gpl(report: dict[str, Any], title: str = "") -> str:
    lines = ["GIMP Palette", f"Name: {re.sub(r'[\r\n]+', ' ', title or 'MAGPIE palette')[:80]}", "Columns: 8", "#"]
    for _group, name, c in named_colors(report):
        r, g, b = (round(x * 255) for x in _rgb01(c["hex"]))
        lines.append(f"{r:3d} {g:3d} {b:3d}\t{name} {c['hex'][:7]}")
    return "\n".join(lines) + "\n"


def _css_string(name: str) -> str:
    return '"' + re.sub(r'["\\\n\r]', "", name) + '"'


def css(report: dict[str, Any], url: str = "") -> str:
    lines = [f"/* Design tokens ripped by MAGPIE from {url.replace('*/', '* /').replace(chr(10), ' ')[:300]} on {time.strftime('%Y-%m-%d')}. */",
             ":root {"]
    for _group, name, c in named_colors(report):
        note = f"  /* site: {', '.join(c.get('vars') or [])} */" if c.get("vars") else ""
        lines.append(f"  --color-{name}: {c['hex']};{note}")
    fonts = report.get("fonts", {})
    fams = {f["id"]: f for f in fonts.get("families", [])}
    seen: set[str] = set()
    for r in fonts.get("roles", []):
        key = "heading" if r["role"].startswith("h") else r["role"]
        if key in seen or not r.get("family"):
            continue
        seen.add(key)
        fam = fams.get(r.get("font_id") or "")
        stack = [r["family"]] + [s for s in (r.get("stack") or []) if s.lower() != r["family"].lower()][:3]
        generic = {"serif": "serif", "sans-serif": "sans-serif", "monospace": "monospace", "display": "sans-serif",
                   "handwriting": "cursive"}.get((fam or {}).get("category", ""), "")
        if generic and generic not in [s.lower() for s in stack]:
            stack.append(generic)
        lines.append(f"  --font-{key}: {', '.join(s if s.lower() in ('serif', 'sans-serif', 'monospace', 'cursive', 'system-ui') else _css_string(s) for s in stack)};")
        if r.get("weight"):
            lines.append(f"  --font-{key}-weight: {r['weight']};")
    for st in report.get("type_scale", {}).get("steps", []):
        if st.get("rem"):
            lines.append(f"  --text-{st['role']}: {st['rem']:g}rem;  /* {st['px']:g}px */")
    layout = report.get("layout", {})
    for i, v in enumerate(layout.get("spacing") or [], 1):
        lines.append(f"  --space-{i}: {v}px;")
    for i, rd in enumerate((report.get("effects", {}).get("radii") or [])[:4], 1):
        lines.append(f"  --radius-{i}: {re.sub(r'[;{}]', '', rd['css'])};")
    for i, sh in enumerate((report.get("effects", {}).get("shadows") or [])[:3], 1):
        lines.append(f"  --shadow-{i}: {re.sub(r'[;{}]', '', sh['css'])};")
    if layout.get("max_width"):
        lines.append(f"  --content-max-width: {layout['max_width']}px;")
    lines.append("}")
    return "\n".join(lines) + "\n"


def json_doc(report: dict[str, Any], url: str = "", title: str = "") -> str:
    doc = {"made_by": "MAGPIE Design Ripper", "url": url, "title": title, "date": time.strftime("%Y-%m-%d %H:%M"),
           **report}
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


def text(report: dict[str, Any], url: str = "", title: str = "") -> str:
    """The plain-text summary (Copy all as text, summary.txt)."""
    out = [f"Design of {title or url}" + (f" ({url})" if title and url else ""), ""]
    pal = report.get("palette", {})
    rows = [c for c in pal.get("colors", []) if c.get("main")] or [c for c in pal.get("colors", []) if c.get("in_use")][:12]
    if rows:
        out.append("Colours" + ("" if pal.get("measured") else " (found in the CSS)"))
        for c in rows:
            share = f", {round(c['share'] * 100)} % of the page" if c.get("share") and c["share"] >= 0.01 else ""
            var = f", {c['vars'][0]}" if c.get("vars") else ""
            out.append(f"  {c['hex']}  {c['role']}{share}{var}")
        out.append("")
    logo = pal.get("images", {}).get("logo")
    if logo:
        out.append("Logo colours: " + ", ".join(c["hex"] for c in logo))
        out.append("")
    fonts = report.get("fonts", {})
    if fonts.get("summary"):
        out.append("Fonts")
        out.extend(f"  {line}" for line in fonts["summary"])
        for f in fonts.get("families", []):
            if f.get("roles") and not f.get("icon_font"):
                where = f"{f['source_label']}" + (f": {f['link']}" if f.get("link") else "")
                out.append(f"  {f['family']}: {where}")
        out.append("")
    ts = report.get("type_scale", {})
    if ts.get("steps"):
        out.append("Type scale: " + " · ".join(f"{s['role']} {s['px']:g}px" for s in ts["steps"])
                   + (f" (about {ts['ratio']:g}, {ts['ratio_name']})" if ts.get("ratio_name") else ""))
    lay = report.get("layout", {})
    if lay.get("spacing"):
        out.append("Spacing: " + " · ".join(str(v) for v in lay["spacing"]))
    if lay.get("max_width"):
        out.append(f"Content width: {lay['max_width']} px")
    if lay.get("breakpoints"):
        out.append("Breakpoints: " + ", ".join(f"{b['kind']}-width {b['px']}px" for b in lay["breakpoints"]))
    eff = report.get("effects", {})
    if eff.get("radii"):
        out.append("Corner radius: " + ", ".join(r["css"] for r in eff["radii"][:5]))
    if eff.get("shadows"):
        out.append(f"Shadow: {eff['shadows'][0]['css']}")
    bw = report.get("built_with") or []
    if bw:
        out.append("Built with (guess): " + ", ".join(b["name"] for b in bw))
    return "\n".join(out).rstrip() + "\n"
