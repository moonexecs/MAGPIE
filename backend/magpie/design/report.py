"""
The Design Ripper's report: everything the scan learned, put together for the tab
(and the exports). Pure: scan.py gathers the inputs (page HTML facts, CSS facts, the
Deep scan's answer, font-file names, image colours, cached brand images) and calls build().

Quick only:  colours are counted in the CSS ("found in CSS"); fonts and sizes come from
             simple selectors (body, h1...), so they are the site's intent, not a measurement.
With Deep:   the running page is measured: colours by the area they cover, the fonts each
             role really renders in, computed tokens. CSS-only colours (an unused utility
             palette, say) are then kept out of the main palette ("not seen on the page").
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from . import color as C
from . import css as S
from . import fonts as F
from .page import PageFacts

MAIN_COLORS = 12
STANDARD_RATIOS = ((1.067, "Minor Second"), (1.125, "Major Second"), (1.2, "Minor Third"), (1.25, "Major Third"),
                   (1.333, "Perfect Fourth"), (1.414, "Augmented Fourth"), (1.5, "Perfect Fifth"),
                   (1.618, "Golden Ratio"))
UA_SIZES = {"h1": 32.0, "h2": 24.0, "h3": 18.72, "h4": 16.0, "h5": 13.28, "h6": 10.72, "body": 16.0, "small": 13.33}
_ICON_FONT = re.compile(r"awesome|material (icons|symbols)|icomoon|bootstrap-icons|glyphicons|dashicons|eicons|"
                        r"fontello|ionicons|feather|lucide|icon", re.I)


@dataclass
class Inputs:
    url: str
    page: PageFacts | None = None
    css: S.CssFacts | None = None
    deep: dict[str, Any] | None = None
    font_files: dict[str, dict[str, Any]] = field(default_factory=dict)      # font file URL -> FontInfo.public()
    font_file_ids: dict[str, str] = field(default_factory=dict)              # font file URL -> cached file id
    image_colors: dict[str, list[tuple[C.RGBA, float]]] = field(default_factory=dict)   # logo | hero -> colours
    brand_images: dict[str, str] = field(default_factory=dict)               # logo | favicon | apple | og | hero -> id
    built_with: list[dict[str, Any]] = field(default_factory=list)
    modes: list[str] = field(default_factory=list)


def _px(v: Any, base: float = 16.0) -> float | None:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    s = str(v or "").strip().lower()
    m = re.fullmatch(r"(-?\d*\.?\d+)(px|rem|em|pt|%)?", s)
    if not m:
        return None
    n, unit = float(m.group(1)), m.group(2) or "px"
    return n * {"px": 1, "rem": 16, "em": base, "pt": 4 / 3, "%": base / 100}[unit]


def _num(x: float, nd: int = 2) -> float:
    return round(x, nd)


# ---------------------------------------------------------------------------
# palette


def _deep_swatches(deep: dict[str, Any]) -> tuple[list[C.Swatch], float]:
    page = deep.get("page") or {}
    area = float(page.get("w") or 0) * float(page.get("h") or 0)
    entries = [e for e in deep.get("colors") or [] if isinstance(e, dict)]
    total_text = sum(float(e.get("text") or 0) for e in entries) or 1.0
    out = []
    for e in entries:
        c = C.parse_color(str(e.get("c") or ""))
        if c is None or c.a <= 0.01:
            continue
        bg, text = float(e.get("bg") or 0), float(e.get("text") or 0)
        uses = {"background": 100 * bg / area if area else 0, "text": 100 * text / total_text}
        for k in ("border", "fill", "outline", "decoration", "gradient", "shadow"):
            if e.get(k):
                uses[k] = float(e[k])
        uses = {k: v for k, v in uses.items() if v}
        where = {str(k): float(v) for k, v in (e.get("where") or {}).items() if isinstance(v, (int, float))}
        out.append(C.Swatch(c, area=bg, text=text, uses=uses, where=where, sources={"deep"},
                            text_share=text / total_text))
    return out, area


def palette(inp: Inputs) -> dict[str, Any]:
    css = inp.css or S.CssFacts()
    tokens = dict(css.tokens)
    deep = inp.deep or {}
    root_vars = {k: str(v) for k, v in (deep.get("vars") or {}).items() if isinstance(k, str) and k.startswith("--")}
    if deep.get("colors"):
        deep_sw, area = _deep_swatches(deep)
        merged = C.merge(deep_sw, area)
        extras: list[C.Swatch] = []
        labs = [s.color.lab() for s in merged]
        for cs in C.merge(css.colors.values(), 0):
            lab = cs.color.lab()
            hit = next((m for m, ml in zip(merged, labs) if abs(m.color.a - cs.color.a) <= 0.1
                        and C.delta_e2000(ml, lab) < C.MERGE_DE), None)
            if hit:
                hit.count += cs.count
                hit.sources.add("css")
                for n in cs.names:
                    if n not in hit.names:
                        hit.names.append(n)
            else:
                extras.append(cs)
        in_use, page_area = merged, area
    else:
        in_use, extras, page_area = C.merge(css.colors.values(), 0), [], 0.0
    # Custom properties that hold a colour name the swatch (resolved values; Deep's computed ones win).
    for name, raw in list(tokens.items()) + list(root_vars.items()):
        c = C.parse_color(S.resolve_vars(raw, tokens).strip())
        if c is None:
            continue
        lab = c.lab()
        for s in in_use + extras:
            if abs(s.color.a - c.a) <= 0.1 and C.delta_e2000(s.color.lab(), lab) < 1.0:
                if name not in s.names:
                    s.names.append(name)
                break
    body_role = (deep.get("roles") or {}).get("body") or {}
    C.guess_roles(in_use, page_area, text_hint=C.parse_color(str(body_role.get("color") or "")))
    ranked = sorted(in_use, key=lambda s: -s.weight(page_area))
    floor = 0.0005 if page_area else 0.0
    main_ids = {id(s) for s in ranked[:MAIN_COLORS] if s.weight(page_area) > floor}
    rows = []
    for s in C.sort_palette(in_use, page_area):
        d = C.swatch_public(s, page_area)
        d["main"] = id(s) in main_ids
        d["in_use"] = True
        rows.append(d)
    for s in sorted(extras, key=lambda s: -s.count)[:200]:
        s.role = "other"
        d = C.swatch_public(s, 0)
        d.update(main=False, in_use=False)
        rows.append(d)
    images = {k: [{"hex": c.hex, "rgb": c.css_rgb(), "hsl": c.css_hsl(), "share": round(sh, 4),
                   "label": C.readable_on(c)} for c, sh in v] for k, v in inp.image_colors.items() if v}
    return {"colors": rows, "measured": bool(page_area), "images": images}


# ---------------------------------------------------------------------------
# fonts


@dataclass
class _Family:
    key: str
    name: str
    real: str = ""
    hosts: set[str] = field(default_factory=set)
    weights: set[int] = field(default_factory=set)
    ranges: list[tuple[int, int]] = field(default_factory=list)
    styles: set[str] = field(default_factory=set)
    has_face: bool = False
    loaded: bool = False
    file: dict[str, Any] | None = None
    file_id: str = ""
    files: int = 0
    roles: list[str] = field(default_factory=list)
    used_weights: set[int] = field(default_factory=set)
    google_weights: list[int] = field(default_factory=list)

    @property
    def display(self) -> str:
        return self.real or self.name


def _faces(inp: Inputs) -> list[S.FontFace]:
    faces = list((inp.css or S.CssFacts()).font_faces)
    for sf in (inp.deep or {}).get("sheet_faces") or []:
        if isinstance(sf, dict) and sf.get("family"):
            ff = S.parse_font_face([("font-family", str(sf.get("family"))), ("src", str(sf.get("src") or "")),
                                    ("font-weight", str(sf.get("weight") or "400")),
                                    ("font-style", str(sf.get("style") or "normal"))], str(sf.get("base") or inp.url))
            if ff and not any(F.key(f.family) == F.key(ff.family) and f.src == ff.src for f in faces):
                faces.append(ff)
    return faces


def font_families(inp: Inputs, roles: dict[str, dict[str, Any]]) -> list[_Family]:
    fams: dict[str, _Family] = {}

    def get(name: str) -> _Family:
        k = F.key(name)
        if k not in fams:
            fams[k] = _Family(key=k, name=name)
        return fams[k]

    for ff in _faces(inp):
        fam = get(ff.family)
        fam.has_face = True
        hosts = {h for h in (F.host_source(u) for u, _f in ff.src) if h}
        if F.host_source(ff.sheet):
            hosts.add(F.host_source(ff.sheet))                       # type: ignore[arg-type]
        fam.hosts |= hosts
        rng = F.weight_range(ff.weight)
        if rng:
            fam.ranges.append(rng)
        else:
            w = F.parse_weight(ff.weight)
            if w:
                fam.weights.add(w)
        fam.styles.add(ff.style)
        for u, _fmt in ff.src:
            info = inp.font_files.get(u)
            if info:
                fam.files += 1
                if fam.file is None:
                    fam.file = info
                    fam.file_id = inp.font_file_ids.get(u, "")
                    real = info.get("family") or ""
                    if real and F.key(real) != fam.key:
                        fam.real = real
                if info.get("weight_range"):
                    fam.ranges.append(tuple(info["weight_range"]))     # type: ignore[arg-type]
    page = inp.page
    for link in (page.stylesheets + page.font_links) if page else []:
        for name, weights, italic in S.google_css_families(link):
            fam = get(name)
            fam.hosts.add("google")
            fam.weights.update(weights)
            if italic:
                fam.styles.add("italic")
    for f in (inp.deep or {}).get("faces") or []:
        if isinstance(f, dict) and f.get("family"):
            fam = get(str(f["family"]))
            if f.get("status") == "loaded":
                fam.loaded = True
            rng = F.weight_range(str(f.get("weight") or ""))
            if rng:
                fam.ranges.append(rng)
            elif F.parse_weight(f.get("weight")):
                fam.weights.add(F.parse_weight(f.get("weight")))      # type: ignore[arg-type]
    for role, r in roles.items():
        if r.get("family") and not F.is_generic(r["family"]):
            fam = get(r["family"])
            fam.roles.append(role)
            if r.get("weight"):
                fam.used_weights.add(r["weight"])
    return list(fams.values())


def _roles(inp: Inputs) -> dict[str, dict[str, Any]]:
    """role -> {family, how, stack, weight, style, size, line_height, letter_spacing, transform, color, bg, measured}"""
    out: dict[str, dict[str, Any]] = {}
    deep_roles = (inp.deep or {}).get("roles") or {}
    if deep_roles:
        for role, r in deep_roles.items():
            if role not in F.ROLE_LABELS or not isinstance(r, dict):
                continue
            size = _px(r.get("size"))
            lh = _px(r.get("line_height"))
            out[role] = {"family": str(r.get("family") or ""), "how": str(r.get("how") or ""),
                         "stack": S.family_names(str(r.get("stack") or "")), "weight": F.parse_weight(r.get("weight")),
                         "style": str(r.get("style") or "normal"), "size": size,
                         "line_height": _num(lh / size) if lh and size else None,
                         "letter_spacing": str(r.get("letter_spacing") or "normal"),
                         "transform": str(r.get("transform") or "none"), "color": str(r.get("color") or ""),
                         "bg": str(r.get("bg") or ""), "sample": str(r.get("sample") or "")[:80],
                         "count": int(r.get("count") or 0), "measured": True}
        return out
    css = inp.css or S.CssFacts()
    t = css.type
    body = t.get("body", {})
    body_stack = S.family_names(S.resolve_vars(body.get("font-family", ""), css.tokens))
    if not body_stack and css.families:
        body_stack = S.family_names(css.families.most_common(1)[0][0])
    faces = {F.key(f.family) for f in css.font_faces}
    google = {F.key(n) for link in (inp.page.stylesheets if inp.page else []) for n, _w, _i in S.google_css_families(link)}

    def pick(stack: list[str]) -> tuple[str, str]:
        for fam in stack:
            k = F.key(fam)
            if k in faces or k in google:
                return fam, "webfont"
            if F.is_generic(fam):
                return fam, "generic"
            if F.is_system(fam):
                return fam, "system"
        return (F.first_real(stack), "guess") if stack else ("", "")

    body_bg = body.get("background-color") or body.get("background") or ""
    for role in F.ROLE_ORDER:
        props = t.get(role, {})
        if not props and role not in ("body",) and not (role.startswith("h") and role in ("h1", "h2", "h3")):
            continue
        stack = S.family_names(props.get("font-family", "")) or body_stack
        if not stack:
            continue
        fam, how = pick(stack)
        size = _px(props.get("font-size"))
        guessed = size is None
        if size is None:
            size = UA_SIZES.get(role)
        lh_raw = props.get("line-height") or (body.get("line-height") if role == "body" else None)
        lh = None
        if lh_raw:
            if re.fullmatch(r"\d*\.?\d+", lh_raw.strip()):
                lh = float(lh_raw)
            else:
                px = _px(lh_raw, size or 16)
                lh = _num(px / size) if px and size else None
        default_w = 700 if role.startswith("h") or role == "button" else 400
        cols = C.find_colors(props.get("color", ""))
        out[role] = {"family": fam, "how": how, "stack": stack,
                     "weight": F.parse_weight(props.get("font-weight")) or default_w,
                     "style": props.get("font-style", "normal"), "size": size, "size_guessed": guessed,
                     "line_height": lh, "letter_spacing": props.get("letter-spacing", "normal"),
                     "transform": props.get("text-transform", "none"),
                     "color": cols[0].hex if cols else "",
                     "bg": (C.find_colors(props.get("background-color") or props.get("background") or "")[:1] or
                            C.find_colors(body_bg)[:1] or [None])[0],
                     "sample": "", "count": 0, "measured": False}
        if isinstance(out[role]["bg"], C.RGBA):
            out[role]["bg"] = out[role]["bg"].hex
        elif out[role]["bg"] is None:
            out[role]["bg"] = ""
    return out


def fonts_section(inp: Inputs) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    roles = _roles(inp)
    fams = font_families(inp, roles)
    by_key = {f.key: f for f in fams}
    fam_rows = []
    ids: dict[str, str] = {}
    for i, f in enumerate(sorted(fams, key=lambda f: (not f.roles, not f.loaded, f.display.lower()))):
        fid = f"f{i + 1}"
        ids[f.key] = fid
        source = F.classify(f.display, f.hosts, f.has_face)
        if source in ("generic",) and not f.roles:
            continue
        g = F.google_lookup(f.display) if source == "google" else None
        link = F.official_link(f.display, source)
        rng = None
        if f.ranges:
            rng = (min(r[0] for r in f.ranges), max(r[1] for r in f.ranges))
        info = f.file or {}
        fam_rows.append({
            "id": fid, "family": g["family"] if g else f.display, "site_name": f.name if f.real else "",
            "source": source, "source_label": F.SOURCE_LABELS[source], "category": g["category"] if g else "",
            "link": link[0] if link else "", "link_label": link[1] if link else "",
            "roles": [r for r in F.ROLE_ORDER if r in f.roles], "used_weights": sorted(f.used_weights),
            "site_weights": sorted(f.weights), "variable": list(rng) if rng else None,
            "google_weights": g["weights"] if g else [],
            "google_missing": sorted(w for w in f.used_weights if g and w not in g["weights"]),
            "styles": sorted(f.styles - {""}), "loaded": f.loaded, "declared": f.has_face,
            "icon_font": bool(_ICON_FONT.search(f.display) or _ICON_FONT.search(f.name)),
            "designer": info.get("designer", ""), "foundry": info.get("foundry", ""),
            "license_url": info.get("license_url", ""), "version": info.get("version", ""),
            "copyright": info.get("copyright", "")[:300], "file_family": info.get("family", ""),
            "file_style": info.get("style", ""), "files": f.files, "preview": f.file_id,
        })
    role_rows = []
    for role in F.ROLE_ORDER:
        r = roles.get(role)
        if not r:
            continue
        f = by_key.get(F.key(r["family"]))
        display = f.display if f else r["family"]
        size = r.get("size")
        role_rows.append({"role": role, "label": F.ROLE_LABELS[role], "family": display,
                          "font_id": ids.get(F.key(r["family"]), "") if f else "", "how": r["how"],
                          "stack": r["stack"][:8], "weight": r["weight"], "weight_name": F.weight_name(r["weight"]),
                          "style": r["style"], "size_px": _num(size, 1) if size else None,
                          "size_rem": _num(size / 16, 3) if size else None, "size_guessed": r.get("size_guessed", False),
                          "line_height": r.get("line_height"), "letter_spacing": r.get("letter_spacing"),
                          "transform": r.get("transform"), "sample": r.get("sample", ""), "measured": r["measured"]})
    return {"roles": role_rows, "families": fam_rows, "summary": summary_lines(role_rows),
            "measured": bool((inp.deep or {}).get("roles"))}, roles


def summary_lines(role_rows: list[dict[str, Any]]) -> list[str]:
    """'Headings (h1–h2): Playfair Display, Bold (700), 56 px / 1.1' · 'Body text: Lato, Regular (400), 16 px / 1.6'"""
    lines = []
    heads = [r for r in role_rows if r["role"].startswith("h")]
    groups: list[list[dict[str, Any]]] = []
    for r in heads:
        if groups and groups[-1][0]["family"] == r["family"] and groups[-1][0]["weight"] == r["weight"]:
            groups[-1].append(r)
        else:
            groups.append([r])

    def tail(r: dict[str, Any]) -> str:
        bits = [f"{r['family'] or '?'}", f"{r['weight_name']} ({r['weight']})" if r["weight"] else ""]
        if r["style"] == "italic":
            bits.append("Italic")
        size = f"{r['size_px']:g} px" if r.get("size_px") else ""
        if size and r.get("line_height"):
            size += f" / {r['line_height']:g}"
        return ", ".join(b for b in bits + [size] if b)

    for g in groups:
        span = g[0]["role"] if len(g) == 1 else f"{g[0]['role']}–{g[-1]['role']}"
        lines.append(f"Headings ({span}): {tail(g[0])}")
    body = next((r for r in role_rows if r["role"] == "body"), None)
    if body:
        lines.append(f"Body text: {tail(body)}")
    for r in role_rows:
        if r["role"] in ("link", "button", "nav", "input", "small", "quote", "code"):
            if body and r["family"] == body["family"] and r["weight"] == body["weight"] and r["role"] != "button":
                continue
            lines.append(f"{r['label']}: {tail(r)}")
    return lines


# ---------------------------------------------------------------------------
# type scale, contrast


def type_scale(role_rows: list[dict[str, Any]]) -> dict[str, Any]:
    steps = [{"role": r["role"], "label": r["label"], "px": r["size_px"], "rem": r["size_rem"],
              "guessed": r.get("size_guessed", False)}
             for r in role_rows if r["role"] in ("h1", "h2", "h3", "h4", "h5", "h6", "body", "small") and r["size_px"]]
    # The ratio between heading steps (h1/h2, h2/h3 ...); body text should sit a whole number of steps below.
    heads = sorted({s["px"] for s in steps if s["role"][0] == "h" and not s["guessed"]}, reverse=True)
    body = next((s["px"] for s in steps if s["role"] == "body" and not s["guessed"]), None)
    ratio, name = None, ""
    logs = [math.log(a / b) for a, b in zip(heads, heads[1:]) if b > 0 and a > b]
    # One heading size: the jump to body text is a scale step only if it is a plausible one (≤ golden ratio).
    if not logs and body and heads and body < heads[-1] <= body * 1.7:
        logs = [math.log(heads[-1] / body)]
    if logs:
        mean = sum(logs) / len(logs)
        ratio = round(math.exp(mean), 3)
        spread = max(abs(x - mean) for x in logs)
        fits_body = True
        if body and heads and heads[-1] > body and mean > 0:
            k = math.log(heads[-1] / body) / mean
            fits_body = abs(k - round(k)) <= 0.3
        near = min(STANDARD_RATIOS, key=lambda r: abs(r[0] - ratio))
        if abs(near[0] - ratio) <= 0.035 and spread <= 0.12 and fits_body and (len(logs) >= 2 or body):
            name = near[1]
    return {"steps": steps, "ratio": ratio, "ratio_name": name}


def contrast_rows(roles: dict[str, dict[str, Any]], role_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for r in role_rows:
        raw = roles.get(r["role"]) or {}
        fg, bg = C.parse_color(raw.get("color")), C.parse_color(raw.get("bg") or "#ffffff")
        if fg is None or bg is None:
            continue
        ratio = C.contrast(fg, bg)
        size = r.get("size_px") or 16
        large = size >= 24 or (size >= 18.66 and (r.get("weight") or 400) >= 700)
        out.append({"role": r["role"], "label": r["label"], "fg": fg.hex, "bg": bg.opaque_hex,
                    "ratio": round(ratio, 2), "large": large, **C.wcag(ratio),
                    "pass": ratio >= (3.0 if large else 4.5)})
    return out


# ---------------------------------------------------------------------------
# tokens, effects, layout


def tokens_section(inp: Inputs) -> dict[str, list[dict[str, str]]]:
    css = inp.css or S.CssFacts()
    deep_vars = {k: str(v) for k, v in ((inp.deep or {}).get("vars") or {}).items() if str(k).startswith("--")}
    groups: dict[str, list[dict[str, str]]] = {"color": [], "size": [], "font": [], "other": []}
    names = list(dict.fromkeys(list(css.tokens) + list(deep_vars)))[:500]
    for n in names:
        raw = css.tokens.get(n, "")
        resolved = S.resolve_vars(raw, css.tokens) if raw else ""
        value = deep_vars.get(n) or resolved or raw
        g = S.token_group(n, value)
        c = C.parse_color(value) if g == "color" else None
        groups[g].append({"name": n, "value": value[:300], "raw": raw[:300] if raw != value else "",
                          "hex": c.hex if c else ""})
    return groups


def _top(counter: Counter, n: int) -> list[dict[str, Any]]:
    return [{"css": k, "count": v} for k, v in counter.most_common(n)]


def effects_section(inp: Inputs) -> dict[str, Any]:
    css = inp.css or S.CssFacts()
    deep = inp.deep or {}

    def pick(key: str, quick: Counter, n: int) -> tuple[list[dict[str, Any]], bool]:
        d = Counter({str(k): int(v) for k, v in (deep.get(key) or {}).items() if isinstance(v, (int, float))})
        if d:
            return _top(d, n), True
        # CSS text: var(--radius) etc. become their values (from :root), so the preview can draw them
        resolved: Counter = Counter()
        for k, v in quick.items():
            r = S.resolve_vars(k, css.tokens).strip() if "var(" in k else k
            resolved["" if "var(" in r else r] += v
        resolved.pop("", None)
        return _top(resolved, n), False

    shadows, m1 = pick("shadows", css.shadows, 8)
    gradients, m2 = pick("gradients", css.gradients, 8)
    radii, m3 = pick("radii", css.radii, 10)
    return {"shadows": shadows, "gradients": gradients, "radii": radii, "measured": m1 or m2 or m3}


def layout_section(inp: Inputs) -> dict[str, Any]:
    css = inp.css or S.CssFacts()
    deep = inp.deep or {}
    sp = Counter({int(k): int(v) for k, v in (deep.get("spacing") or {}).items() if str(k).isdigit()}) or css.spacing
    common = [v for v, c in sp.most_common(14) if c >= 2] or [v for v, _c in sp.most_common(8)]
    mw = Counter({int(k): int(v) for k, v in (deep.get("max_widths") or {}).items() if str(k).isdigit()}) or css.max_widths
    bps = Counter(css.breakpoints)
    for text, n in (deep.get("media") or {}).items():
        for kind, num, unit in S._MEDIA_W.findall(str(text)):
            px = round(float(num) * (16 if unit.lower() in ("em", "rem") else 1))
            if 200 <= px <= 3000 and (kind.lower(), px) not in css.breakpoints:
                bps[(kind.lower(), px)] += int(n) if isinstance(n, int) else 1
    return {"spacing": sorted(common)[:12], "max_width": mw.most_common(1)[0][0] if mw else None,
            "breakpoints": [{"kind": k, "px": px, "count": c} for (k, px), c in
                            sorted(bps.most_common(14), key=lambda x: (x[0][1], x[0][0]))],
            "measured": bool(deep.get("spacing"))}


def brand_section(inp: Inputs) -> dict[str, Any]:
    page = inp.page or PageFacts(url=inp.url)
    meta = {**page.meta, **{k: v for k, v in ((inp.deep or {}).get("meta") or {}).items() if v}}
    themes = list(dict.fromkeys(page.theme_colors + ([meta["theme-color"]] if meta.get("theme-color") else [])))
    theme_hex = [c.hex for c in (C.parse_color(t) for t in themes) if c]
    title = page.title or str((inp.deep or {}).get("title") or "")
    site = page.site_name or meta.get("og:site_name") or meta.get("application-name") or ""
    if not site and title:
        parts = re.split(r"\s+[|–—·-]\s+", title)
        site = parts[-1] if len(parts) > 1 else ""
    return {"site_name": site[:120], "title": title[:200], "description": (meta.get("description") or "")[:300],
            "theme_colors": theme_hex[:4], "mask_color": (C.parse_color(page.mask_color).hex
                                                           if C.parse_color(page.mask_color) else ""),
            "images": dict(inp.brand_images), "generator": (meta.get("generator") or "")[:100]}


# ---------------------------------------------------------------------------


def build(inp: Inputs) -> dict[str, Any]:
    fonts, roles = fonts_section(inp)
    css = inp.css or S.CssFacts()
    deep = inp.deep or {}
    return {
        "palette": palette(inp),
        "fonts": fonts,
        "type_scale": type_scale(fonts["roles"]),
        "contrast": contrast_rows(roles, fonts["roles"]),
        "tokens": tokens_section(inp),
        "effects": effects_section(inp),
        "layout": layout_section(inp),
        "brand": brand_section(inp),
        "built_with": inp.built_with,
        "stats": {"stylesheets": css.sheets, "css_chars": css.chars, "rules": css.rules,
                  "font_faces": len(css.font_faces), "font_files": len(inp.font_files),
                  "elements": int(deep.get("elements") or 0), "deep": bool(deep), "modes": list(inp.modes)},
    }
