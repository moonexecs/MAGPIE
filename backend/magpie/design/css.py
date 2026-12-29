"""
What a page's CSS says about its design (Design Ripper, Quick scan). Pure functions
on text; ripper/scan.py fetches the stylesheets (same fetcher, same limits as the
Image Ripper) and hands their text here.

From every rule (nested @media / @supports / @layer / CSS nesting included):
  colours        hex, rgb(), hsl(), lab(), oklch(), color(), named...: counted, with what
                 they are used for (text, background, border, fill, gradient, shadow) and
                 where (buttons, links, headings...); custom properties that hold them
  tokens         every --custom-property of :root / html / body, with var() resolved
  @font-face     family, weight (range), style, display, unicode-range, src URLs + formats
  type           font-family / weight / size / line-height / letter-spacing of body, h1-h6,
                 links, buttons... from simple selectors (the Quick scan's best guess)
  effects        box-shadow, gradients, border-radius (most used first)
  layout         margin / padding / gap values (the spacing scale), max-width, breakpoints

Reuses the Image Ripper's CSS helpers (comment stripping, unescaping, URL resolving).
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Iterable

from ..ripper.parse import _COMMENT, _URL, _css_unescape, absolute
from . import color as C

MAX_CSS = 4 * 1024 * 1024                 # characters read per stylesheet (as the Image Ripper)
MAX_RULES = 60000
_TOKENS = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[{};]')
_PX = re.compile(r"(-?\d*\.?\d+)(px|rem|em)\b", re.I)
_MEDIA_W = re.compile(r"\(\s*(min|max)-width\s*:\s*(\d*\.?\d+)\s*(px|em|rem)\s*\)", re.I)
_MEDIA_RANGE = re.compile(r"width\s*(>=|<=|>|<)\s*(\d*\.?\d+)\s*(px|em|rem)|(\d*\.?\d+)\s*(px|em|rem)\s*(>=|<=|>|<)\s*width",
                          re.I)
_GRADIENT = re.compile(r"(?:repeating-)?(?:linear|radial|conic)-gradient\(", re.I)
ROLE_TAGS = {"body": "body", "html": "body", "p": "body", "h1": "h1", "h2": "h2", "h3": "h3", "h4": "h4", "h5": "h5",
             "h6": "h6", "a": "link", "button": "button", "nav": "nav", "input": "input", "small": "small",
             "li": "body", "blockquote": "quote", "code": "code", "pre": "code"}
ROLE_COLOR_PROPS = ("color", "background-color", "background")
TYPE_PROPS = ("font-family", "font-weight", "font-style", "font-size", "line-height", "letter-spacing", "text-transform")


@dataclass
class FontFace:
    family: str
    weight: str = "400"
    style: str = "normal"
    display: str = ""
    unicode_range: str = ""
    src: list[tuple[str, str]] = field(default_factory=list)    # (absolute url, format)
    local: list[str] = field(default_factory=list)
    sheet: str = ""

    def public(self) -> dict[str, Any]:
        return {"family": self.family, "weight": self.weight, "style": self.style, "display": self.display,
                "unicode_range": self.unicode_range[:120], "formats": sorted({f for _u, f in self.src if f})}


@dataclass
class CssFacts:
    colors: dict[str, C.Swatch] = field(default_factory=dict)       # hex -> swatch
    tokens: dict[str, str] = field(default_factory=dict)            # --name -> raw value (root scope)
    font_faces: list[FontFace] = field(default_factory=list)
    families: Counter = field(default_factory=Counter)              # font-family stacks in use
    type: dict[str, dict[str, str]] = field(default_factory=dict)   # role -> {prop: value}
    shadows: Counter = field(default_factory=Counter)
    gradients: Counter = field(default_factory=Counter)
    radii: Counter = field(default_factory=Counter)
    spacing: Counter = field(default_factory=Counter)               # px -> count
    max_widths: Counter = field(default_factory=Counter)            # px -> count
    breakpoints: Counter = field(default_factory=Counter)           # (min|max, px) -> count
    sheets: int = 0
    chars: int = 0
    rules: int = 0


# ---------------------------------------------------------------------------
# a small CSS walker


def rules(css: str) -> Iterable[tuple[list[str], str, list[tuple[str, str]]]]:
    """
    (enclosing at-rule preludes, selector or at-rule prelude, [(property, value)]) for every block,
    innermost first. Strings are skipped when looking for braces; unbalanced CSS ends quietly.
    """
    css = _COMMENT.sub(" ", (css or "")[:MAX_CSS])
    stack: list[str] = []
    decls: list[list[str]] = [[]]
    last = 0
    count = 0
    for m in _TOKENS.finditer(css):
        t = m.group(0)
        if len(t) > 1:                       # a string: part of whatever surrounds it
            continue
        if t == "{":
            stack.append(css[last:m.start()].strip())
            decls.append([])
            last = m.end()
        elif t == ";":
            if stack:
                decls[-1].append(css[last:m.start()])
            last = m.end()
        else:                                # "}"
            if not stack:
                last = m.end()
                continue
            decls[-1].append(css[last:m.start()])
            prelude = stack.pop()
            body = decls.pop()
            count += 1
            if count > MAX_RULES:
                return
            pairs = []
            for d in body:
                name, colon, value = d.partition(":")
                name = name.strip()
                if colon and name and not name.startswith("@") and "{" not in name:
                    value = re.sub(r"\s*!important\s*$", "", value.strip(), flags=re.I)
                    pairs.append((name if name.startswith("--") else name.lower(), value))
            yield list(stack), prelude, pairs
            last = m.end()


def _px(value: str, base: float = 16.0) -> list[float]:
    out = []
    for n, unit in _PX.findall(value):
        v = float(n)
        out.append(v * base if unit.lower() in ("rem", "em") else v)
    return out


def _functions(value: str, start: re.Pattern[str]) -> list[str]:
    """Whole function calls (balanced parentheses) starting where `start` matches."""
    out = []
    for m in start.finditer(value):
        depth, i = 0, m.end() - 1
        while i < len(value):
            ch = value[i]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    out.append(value[m.start():i + 1])
                    break
            i += 1
    return out


def _norm(v: str) -> str:
    return re.sub(r"\s+", " ", v.strip())[:400]


_WHERE = (("buttons", re.compile(r"\bbutton\b|\.btn|button|\[type=.?submit|\.cta\b", re.I)),
          ("links", re.compile(r"(^|[\s>+~,(])a(\b|:|\[|\.)|\blink\b", re.I)),
          ("headings", re.compile(r"\bh[1-6]\b|heading|title", re.I)),
          ("navigation", re.compile(r"\bnav\b|menu|navbar", re.I)),
          ("header", re.compile(r"\bheader\b|masthead", re.I)),
          ("footer", re.compile(r"\bfooter\b", re.I)),
          ("inputs", re.compile(r"\binput\b|textarea|select\b|\bform\b", re.I)),
          ("body", re.compile(r"^\s*(html|body|:root)\s*$", re.I)))


def where_of(selector: str) -> list[str]:
    return [name for name, rx in _WHERE if rx.search(selector or "")]


def _use_of(prop: str) -> str | None:
    if prop == "color":
        return "text"
    if prop.startswith("background"):
        return "background"
    if prop.startswith("border") and not prop.endswith("radius"):
        return "border"
    if prop.startswith("outline"):
        return "outline"
    if prop in ("fill", "stroke", "stop-color", "flood-color", "lighting-color"):
        return "fill"
    if prop in ("box-shadow", "text-shadow", "filter", "drop-shadow"):
        return "shadow"
    if prop.startswith("text-decoration") or prop == "column-rule-color":
        return "decoration"
    if prop in ("caret-color", "accent-color", "scrollbar-color"):
        return "css"
    return None


def _root_selector(sel: str) -> bool:
    parts = [p.strip().lower() for p in sel.split(",")]
    return any(p in (":root", "html", "body", ":host", "html:root") or p.startswith((":root[", "html[", "html.",
                                                                                     ":root:", ":root."))
               for p in parts)


def _simple_roles(sel: str) -> list[str]:
    """Roles a selector styles directly: 'h1', '.post h2' -> h2, 'body' -> body (not 'h1 span')."""
    out = []
    for part in sel.split(","):
        part = part.strip()
        last = re.split(r"[\s>+~]+", part)[-1] if part else ""
        m = re.fullmatch(r"([a-zA-Z][a-zA-Z0-9]*)(?::(?:hover|focus|visited|link|where\([^)]*\)|is\([^)]*\)))?", last)
        if m and m.group(1).lower() in ROLE_TAGS:
            out.append(ROLE_TAGS[m.group(1).lower()])
    return out


def font_shorthand(value: str) -> dict[str, str]:
    """'italic 700 16px/1.5 "Inter", sans-serif' -> {font-style, font-weight, font-size, line-height, font-family}."""
    m = re.match(r"^\s*(.*?)(\d*\.?\d+(?:px|rem|em|%|pt)|xx-small|x-small|small|medium|large|x-large|xx-large|"
                 r"smaller|larger)(?:\s*/\s*([^\s,]+))?\s+(.+)$", value or "", re.I)
    if not m:
        return {}
    out = {"font-size": m.group(2), "font-family": m.group(4).strip()}
    if m.group(3):
        out["line-height"] = m.group(3)
    for tok in m.group(1).split():
        t = tok.lower()
        if t in ("italic", "oblique"):
            out["font-style"] = t
        elif t in ("bold", "bolder", "lighter") or re.fullmatch(r"[1-9]00", t):
            out["font-weight"] = t
    return out


def parse_font_face(pairs: list[tuple[str, str]], sheet_url: str) -> FontFace | None:
    d = {k.lower(): v for k, v in pairs}
    fam = family_names(d.get("font-family", ""))
    if not fam:
        return None
    ff = FontFace(family=fam[0], weight=_norm(d.get("font-weight", "400")) or "400",
                  style=_norm(d.get("font-style", "normal")).lower() or "normal",
                  display=_norm(d.get("font-display", "")).lower(), unicode_range=_norm(d.get("unicode-range", "")),
                  sheet=sheet_url)
    for part in _split_commas(d.get("src", "")):
        um = _URL.search(part)
        fm = re.search(r"format\(\s*['\"]?([\w-]+)", part, re.I)
        lm = re.search(r"local\(\s*['\"]?([^'\")]+)", part, re.I)
        if um:
            raw = _css_unescape(um.group(1) if um.group(1) is not None else um.group(2) if um.group(2) is not None
                                else um.group(3) or "").strip()
            u = absolute(sheet_url, raw)
            if u:
                ff.src.append((u, (fm.group(1).lower() if fm else _format_from_url(u))))
        elif lm:
            ff.local.append(lm.group(1).strip())
    return ff


def _format_from_url(u: str) -> str:
    path = u.split("?")[0].lower()
    for ext, f in ((".woff2", "woff2"), (".woff", "woff"), (".ttf", "truetype"), (".otf", "opentype"),
                   (".eot", "embedded-opentype"), (".svg", "svg")):
        if path.endswith(ext):
            return f
    return ""


def _split_commas(value: str) -> list[str]:
    out, depth, cur, quote = [], 0, [], ""
    for ch in value or "":
        if quote:
            cur.append(ch)
            if ch == quote:
                quote = ""
            continue
        if ch in "\"'":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            out.append("".join(cur))
            cur = []
            continue
        cur.append(ch)
    if "".join(cur).strip():
        out.append("".join(cur))
    return out


def family_names(stack: str) -> list[str]:
    """'"Open Sans", Arial, sans-serif' -> ['Open Sans', 'Arial', 'sans-serif'] (var(...) dropped)."""
    out = []
    for part in _split_commas(_css_unescape(stack or "")):
        p = part.strip().strip("'\"").strip()
        if p and "var(" not in p.lower() and len(p) < 120:
            out.append(re.sub(r"\s+", " ", p))
    return out


def resolve_vars(value: str, tokens: dict[str, str], depth: int = 0) -> str:
    """Replace var(--x, fallback) with the token's value (8 levels at most)."""
    if depth > 8 or "var(" not in value:
        return value

    def sub(m: re.Match[str]) -> str:
        name, fallback = m.group(1), (m.group(2) or "").strip()
        if name in tokens:
            return resolve_vars(tokens[name], tokens, depth + 1)
        return resolve_vars(fallback, tokens, depth + 1) if fallback else m.group(0)
    return re.sub(r"var\(\s*(--[\w-]+)\s*(?:,\s*([^()]*(?:\([^()]*\)[^()]*)*))?\)", sub, value)


def token_group(name: str, value: str) -> str:
    """color | size | font | other, for the Tokens card."""
    v = value.strip()
    low = name.lower()
    if C.parse_color(v) is not None or (len(C.find_colors(v)) == 1 and not _GRADIENT.search(v)
                                         and not re.search(r"\d(px|rem|em)\b", v)):
        return "color"
    if "font" in low and ("family" in low or re.search(r"[A-Za-z]{3,}", v) and not _PX.search(v)) \
            and not re.fullmatch(r"\d+", v):
        return "font"
    if re.fullmatch(r"-?\d*\.?\d+(px|rem|em|%|vw|vh|ch|ex|pt)?", v) or v.startswith(("calc(", "clamp(", "min(", "max(")):
        return "size"
    return "other"


# ---------------------------------------------------------------------------


def _add_color(facts: CssFacts, c: C.RGBA, use: str | None, where: list[str], token: str | None = None) -> None:
    sw = facts.colors.get(c.hex)
    if sw is None:
        sw = facts.colors[c.hex] = C.Swatch(c, sources={"css"})
    sw.count += 1
    if use:
        sw.uses[use] = sw.uses.get(use, 0) + 1
    for w in where:
        sw.where[w] = sw.where.get(w, 0) + 1
    if token and token not in sw.names:
        sw.names.append(token)


def analyze(sheets: list[tuple[str, str]], facts: CssFacts | None = None) -> CssFacts:
    """[(css text, the URL it came from: a stylesheet, or the page for <style> / style="")] -> CssFacts."""
    facts = facts or CssFacts()
    later: list[tuple[str, str, list[str]]] = []      # (prop, value, where) using var(): resolved at the end
    for css, url in sheets:
        facts.sheets += 1
        facts.chars += len(css or "")
        for ats, prelude, pairs in rules(css):
            facts.rules += 1
            pl = prelude.lower()
            if pl.startswith("@media"):
                for kind, n, unit in _MEDIA_W.findall(prelude):
                    px = round(float(n) * (16 if unit.lower() in ("em", "rem") else 1))
                    if 200 <= px <= 3000:
                        facts.breakpoints[(kind.lower(), px)] += 1
                for m in _MEDIA_RANGE.finditer(prelude):
                    if m.group(1):
                        op, n, unit = m.group(1), m.group(2), m.group(3)
                        kind = "min" if op.startswith(">") else "max"
                    else:
                        n, unit, op = m.group(4), m.group(5), m.group(6)
                        kind = "min" if op.startswith("<") else "max"
                    px = round(float(n) * (16 if unit.lower() in ("em", "rem") else 1))
                    if 200 <= px <= 3000:
                        facts.breakpoints[(kind, px)] += 1
                continue
            if pl.startswith("@font-face"):
                ff = parse_font_face(pairs, url)
                if ff:
                    facts.font_faces.append(ff)
                continue
            if pl.startswith("@") or any(a.lower().startswith(("@keyframes", "@-webkit-keyframes", "@font-feature"))
                                         for a in ats):
                continue
            where = where_of(prelude)
            root = _root_selector(prelude) and not any(a.lower().startswith("@media") for a in ats)
            roles = _simple_roles(prelude)
            for prop, value in pairs:
                if prop.startswith("--"):
                    if root and prop not in facts.tokens:
                        facts.tokens[prop] = value.strip()[:500]
                    elif root:
                        facts.tokens[prop] = value.strip()[:500]   # a later :root wins, like the cascade
                    for c in C.find_colors(value):
                        _add_color(facts, c, None, [], prop if root else None)
                    continue
                if "var(" in value:
                    later.append((prop, value, where))
                use = _use_of(prop)
                if use or prop in ("background", "background-image", "border-image"):
                    for c in C.find_colors(value):
                        _add_color(facts, c, "gradient" if _GRADIENT.search(value) and use == "background" else use,
                                   where)
                if prop in ("box-shadow",) and value.strip().lower() not in ("none", "initial", "inherit", "unset"):
                    facts.shadows[_norm(value)] += 1
                if prop in ("background", "background-image", "border-image", "border-image-source"):
                    for g in _functions(value, _GRADIENT):
                        facts.gradients[_norm(g)] += 1
                if prop == "border-radius" or (prop.startswith("border-") and prop.endswith("-radius")):
                    v = _norm(value)
                    if v and v not in ("0", "0px", "inherit", "initial", "unset"):
                        facts.radii[v] += 1
                if prop in ("margin", "padding", "gap", "row-gap", "column-gap", "grid-gap") or \
                        prop.startswith(("margin-", "padding-")):
                    for px in _px(value):
                        if 0 < px <= 400:
                            facts.spacing[round(px)] += 1
                if prop == "max-width" and not ats:
                    for px in _px(value):
                        if 480 <= px <= 2400:
                            facts.max_widths[round(px)] += 1
                if prop == "font-family":
                    facts.families[_norm(value)] += 1
                if prop == "font":
                    fs = font_shorthand(value)
                    if fs.get("font-family"):
                        facts.families[_norm(fs["font-family"])] += 1
                    for r in roles:
                        facts.type.setdefault(r, {}).update(fs)
                if (prop in TYPE_PROPS or prop in ROLE_COLOR_PROPS) and not ats:
                    for r in roles:
                        facts.type.setdefault(r, {})[prop] = value.strip()
    # Values written as var(--x): count the colour the variable holds.
    for prop, value, where in later:
        resolved = resolve_vars(value, facts.tokens)
        if resolved == value:
            continue
        use = _use_of(prop)
        if use:
            for c in C.find_colors(resolved):
                _add_color(facts, c, use, where)
                facts.colors[c.hex].count -= 1          # used, not written again
        if prop == "font-family":
            facts.families[_norm(resolved)] += 1
    for role, props in facts.type.items():
        for k, v in list(props.items()):
            if "var(" in v:
                props[k] = resolve_vars(v, facts.tokens)
    return facts


def google_css_families(url: str) -> list[tuple[str, list[int], bool]]:
    """
    fonts.googleapis.com/css2?family=Open+Sans:ital,wght@0,400;1,700&family=Lato  (and the old css?family=A:400,700|B)
    -> [(family, weights, italic?)]. Families and weights straight from the link.
    """
    from urllib.parse import parse_qs, unquote_plus, urlsplit
    try:
        p = urlsplit(url)
    except ValueError:
        return []
    if (p.hostname or "").lower() not in ("fonts.googleapis.com", "fonts.bunny.net"):
        return []
    q = parse_qs(p.query, keep_blank_values=True)
    out: list[tuple[str, list[int], bool]] = []
    fams = q.get("family", [])
    if p.path.rstrip("/").endswith("/css") and fams:            # css v1: A:400,700|B
        fams = [f for x in fams for f in x.split("|")]
    for raw in fams:
        name, _, spec = unquote_plus(raw).partition(":")
        name = name.strip()
        if not name:
            continue
        weights: set[int] = set()
        italic = False
        if "@" in spec:                                          # css2: ital,wght@0,400;1,700  or  wght@300..800
            axes, _, vals = spec.partition("@")
            names = [a.strip() for a in axes.split(",")]
            for tup in vals.split(";"):
                parts = tup.split(",")
                for axis, val in zip(names, parts):
                    if axis == "ital" and val.strip() == "1":
                        italic = True
                    elif axis == "wght":
                        if ".." in val:
                            lo, _, hi = val.partition("..")
                            try:
                                weights.update(w for w in range(100, 1000, 100) if float(lo) <= w <= float(hi))
                            except ValueError:
                                pass
                        elif val.strip().isdigit():
                            weights.add(int(val))
        elif spec:                                               # v1: 400,700italic,900i
            for tok in spec.split(","):
                tok = tok.strip().lower()
                m = re.match(r"(\d{3})?(i|italic)?$", tok)
                if m and (m.group(1) or m.group(2)):
                    weights.add(int(m.group(1) or 400))
                    italic = italic or bool(m.group(2))
                elif tok in ("bold", "b"):
                    weights.add(700)
                elif tok == "regular":
                    weights.add(400)
        out.append((name, sorted(weights) or [400], italic))
    return out
