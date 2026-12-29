"""
Colours for the Design Ripper: parsing every CSS colour syntax, conversions,
perceptual merging, role guesses and WCAG contrast. Pure stdlib (math).

Parsing (parse_color): #rgb #rgba #rrggbb #rrggbbaa, rgb()/rgba() with commas or
with spaces and "/ alpha", percentages, hsl()/hsla() (deg, rad, grad, turn), hwb(),
lab()/lch() (CIE, D50 as CSS says), oklab()/oklch(), color(srgb | srgb-linear |
display-p3 | ...), the 148 named colours and transparent. currentColor and anything
unknown give None. Wide-gamut colours are clipped into sRGB (what a hex code can hold).

Merging uses CIELAB (D65) and ΔE2000 (Sharma, Wu & Dalal 2005): two colours closer than
MERGE_DE (about the "just noticeable" difference) are one colour.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

MERGE_DE = 2.3

NAMED: dict[str, str] = dict(x.split(":") for x in (
    "aliceblue:f0f8ff antiquewhite:faebd7 aqua:00ffff aquamarine:7fffd4 azure:f0ffff beige:f5f5dc bisque:ffe4c4 "
    "black:000000 blanchedalmond:ffebcd blue:0000ff blueviolet:8a2be2 brown:a52a2a burlywood:deb887 "
    "cadetblue:5f9ea0 chartreuse:7fff00 chocolate:d2691e coral:ff7f50 cornflowerblue:6495ed cornsilk:fff8dc "
    "crimson:dc143c cyan:00ffff darkblue:00008b darkcyan:008b8b darkgoldenrod:b8860b darkgray:a9a9a9 "
    "darkgreen:006400 darkgrey:a9a9a9 darkkhaki:bdb76b darkmagenta:8b008b darkolivegreen:556b2f "
    "darkorange:ff8c00 darkorchid:9932cc darkred:8b0000 darksalmon:e9967a darkseagreen:8fbc8f "
    "darkslateblue:483d8b darkslategray:2f4f4f darkslategrey:2f4f4f darkturquoise:00ced1 darkviolet:9400d3 "
    "deeppink:ff1493 deepskyblue:00bfff dimgray:696969 dimgrey:696969 dodgerblue:1e90ff firebrick:b22222 "
    "floralwhite:fffaf0 forestgreen:228b22 fuchsia:ff00ff gainsboro:dcdcdc ghostwhite:f8f8ff gold:ffd700 "
    "goldenrod:daa520 gray:808080 green:008000 greenyellow:adff2f grey:808080 honeydew:f0fff0 hotpink:ff69b4 "
    "indianred:cd5c5c indigo:4b0082 ivory:fffff0 khaki:f0e68c lavender:e6e6fa lavenderblush:fff0f5 "
    "lawngreen:7cfc00 lemonchiffon:fffacd lightblue:add8e6 lightcoral:f08080 lightcyan:e0ffff "
    "lightgoldenrodyellow:fafad2 lightgray:d3d3d3 lightgreen:90ee90 lightgrey:d3d3d3 lightpink:ffb6c1 "
    "lightsalmon:ffa07a lightseagreen:20b2aa lightskyblue:87cefa lightslategray:778899 lightslategrey:778899 "
    "lightsteelblue:b0c4de lightyellow:ffffe0 lime:00ff00 limegreen:32cd32 linen:faf0e6 magenta:ff00ff "
    "maroon:800000 mediumaquamarine:66cdaa mediumblue:0000cd mediumorchid:ba55d3 mediumpurple:9370db "
    "mediumseagreen:3cb371 mediumslateblue:7b68ee mediumspringgreen:00fa9a mediumturquoise:48d1cc "
    "mediumvioletred:c71585 midnightblue:191970 mintcream:f5fffa mistyrose:ffe4e1 moccasin:ffe4b5 "
    "navajowhite:ffdead navy:000080 oldlace:fdf5e6 olive:808000 olivedrab:6b8e23 orange:ffa500 "
    "orangered:ff4500 orchid:da70d6 palegoldenrod:eee8aa palegreen:98fb98 paleturquoise:afeeee "
    "palevioletred:db7093 papayawhip:ffefd5 peachpuff:ffdab9 peru:cd853f pink:ffc0cb plum:dda0dd "
    "powderblue:b0e0e6 purple:800080 rebeccapurple:663399 red:ff0000 rosybrown:bc8f8f royalblue:4169e1 "
    "saddlebrown:8b4513 salmon:fa8072 sandybrown:f4a460 seagreen:2e8b57 seashell:fff5ee sienna:a0522d "
    "silver:c0c0c0 skyblue:87ceeb slateblue:6a5acd slategray:708090 slategrey:708090 snow:fffafa "
    "springgreen:00ff7f steelblue:4682b4 tan:d2b48c teal:008080 thistle:d8bfd8 tomato:ff6347 "
    "turquoise:40e0d0 violet:ee82ee wheat:f5deb3 white:ffffff whitesmoke:f5f5f5 yellow:ffff00 "
    "yellowgreen:9acd32").split())


@dataclass(frozen=True)
class RGBA:
    """An sRGB colour: r, g, b 0-255 (ints), a 0-1."""
    r: int
    g: int
    b: int
    a: float = 1.0

    @property
    def hex(self) -> str:
        h = f"#{self.r:02x}{self.g:02x}{self.b:02x}"
        return h + f"{round(self.a * 255):02x}" if self.a < 0.999 else h

    @property
    def opaque_hex(self) -> str:
        return f"#{self.r:02x}{self.g:02x}{self.b:02x}"

    def css_rgb(self) -> str:
        return f"rgb({self.r} {self.g} {self.b}" + (f" / {_num(self.a)})" if self.a < 0.999 else ")")

    def hsl(self) -> tuple[int, int, int]:
        h, s, l = rgb_to_hsl(self.r, self.g, self.b)
        return round(h) % 360, round(s), round(l)

    def css_hsl(self) -> str:
        h, s, l = self.hsl()
        return f"hsl({h} {s}% {l}%" + (f" / {_num(self.a)})" if self.a < 0.999 else ")")

    def lab(self) -> tuple[float, float, float]:
        return rgb_to_lab(self.r, self.g, self.b)

    def over(self, bg: "RGBA") -> "RGBA":
        """This colour painted over an opaque background (alpha compositing)."""
        a = self.a
        return RGBA(round(self.r * a + bg.r * (1 - a)), round(self.g * a + bg.g * (1 - a)),
                    round(self.b * a + bg.b * (1 - a)), 1.0)


def _num(x: float) -> str:
    return f"{x:.3f}".rstrip("0").rstrip(".") or "0"


# ---------------------------------------------------------------------------
# parsing


_HEX = re.compile(r"^#([0-9a-fA-F]{3,8})$")
_FUNC = re.compile(r"^([a-zA-Z-]+)\(\s*(.*?)\s*\)$", re.S)


def _clamp(x: float, lo: float = 0.0, hi: float = 255.0) -> float:
    return lo if x < lo else hi if x > hi else x


def _parts(body: str) -> tuple[list[str], str | None]:
    """'255, 0, 0, .5' / '255 0 0 / 50%' -> (['255','0','0'], '.5' | None)."""
    alpha = None
    if "/" in body:
        body, _, alpha = body.partition("/")
        alpha = alpha.strip()
    items = [p for p in re.split(r"[\s,]+", body.strip()) if p]
    if alpha is None and len(items) == 4:
        items, alpha = items[:3], items[3]
    return items, alpha


def _number(tok: str, pct_scale: float = 1.0) -> float:
    """'50%' -> 50 * pct_scale / 100 ... ; 'none' -> 0. Raises ValueError."""
    tok = tok.strip().lower()
    if tok == "none":
        return 0.0
    if tok.endswith("%"):
        return float(tok[:-1]) * pct_scale / 100.0
    return float(tok)


def _alpha(tok: str | None) -> float:
    if tok is None:
        return 1.0
    return _clamp(_number(tok, 1.0), 0.0, 1.0)


def _hue(tok: str) -> float:
    tok = tok.strip().lower()
    if tok == "none":
        return 0.0
    for unit, k in (("deg", 1.0), ("grad", 0.9), ("rad", 180 / math.pi), ("turn", 360.0)):
        if tok.endswith(unit):
            return float(tok[: -len(unit)]) * k
    return float(tok)


def _from_linear(rl: float, gl: float, bl: float, a: float) -> RGBA:
    return RGBA(*(round(_clamp(_gamma(c) * 255)) for c in (rl, gl, bl)), round(a, 3))


def parse_color(text: str | None) -> RGBA | None:
    """Any CSS colour -> RGBA; None for currentColor, inherit, var(...), or anything unreadable."""
    if not text:
        return None
    s = text.strip()
    low = s.lower()
    if low == "transparent":
        return RGBA(0, 0, 0, 0.0)
    if low in NAMED:
        h = NAMED[low]
        return RGBA(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    m = _HEX.match(s)
    if m:
        h = m.group(1)
        if len(h) in (3, 4):
            h = "".join(c * 2 for c in h)
        if len(h) not in (6, 8):
            return None
        a = int(h[6:8], 16) / 255 if len(h) == 8 else 1.0
        return RGBA(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), round(a, 3))
    m = _FUNC.match(s)
    if not m or "var(" in low or "calc(" in low:
        return None
    fn, body = m.group(1).lower(), m.group(2)
    try:
        if fn in ("rgb", "rgba"):
            items, alpha = _parts(body)
            if len(items) != 3:
                return None
            r, g, b = (_clamp(_number(t, 255.0)) for t in items)
            return RGBA(round(r), round(g), round(b), round(_alpha(alpha), 3))
        if fn in ("hsl", "hsla"):
            items, alpha = _parts(body)
            if len(items) != 3:
                return None
            h = _hue(items[0])
            sat = _clamp(_number(items[1].rstrip("%")), 0, 100)
            lig = _clamp(_number(items[2].rstrip("%")), 0, 100)
            r, g, b = hsl_to_rgb(h, sat, lig)
            return RGBA(r, g, b, round(_alpha(alpha), 3))
        if fn == "hwb":
            items, alpha = _parts(body)
            if len(items) != 3:
                return None
            h = _hue(items[0])
            w = _clamp(_number(items[1].rstrip("%")), 0, 100) / 100
            bk = _clamp(_number(items[2].rstrip("%")), 0, 100) / 100
            if w + bk >= 1:
                g = round(255 * w / (w + bk))
                return RGBA(g, g, g, round(_alpha(alpha), 3))
            r, g, b = hsl_to_rgb(h, 100, 50)
            f = lambda c: round(c * (1 - w - bk) + 255 * w)  # noqa: E731
            return RGBA(f(r), f(g), f(b), round(_alpha(alpha), 3))
        if fn in ("lab", "lch", "oklab", "oklch"):
            items, alpha = _parts(body)
            if len(items) != 3:
                return None
            ok = fn.startswith("ok")
            l_ = _number(items[0], 1.0 if ok else 100.0)
            if ok and not items[0].strip().endswith("%") and l_ > 1.5:
                l_ /= 100.0                                        # "oklch(70 ...)" written as a percent number
            if fn.endswith("lch"):
                c = _number(items[1], 0.4 if ok else 150.0)
                h = math.radians(_hue(items[2]))
                a_, b_ = c * math.cos(h), c * math.sin(h)
            else:
                a_ = _number(items[1], 0.4 if ok else 125.0)
                b_ = _number(items[2], 0.4 if ok else 125.0)
            lin = oklab_to_linear(l_, a_, b_) if ok else lab_d50_to_linear(l_, a_, b_)
            return _from_linear(*lin, _alpha(alpha))
        if fn == "color":
            main, _, alpha_s = body.partition("/")
            items, alpha = main.split(), (alpha_s.strip() or None)
            if len(items) != 4:
                return None
            space, vals = items[0].lower(), [_number(t, 1.0) for t in items[1:]]
            lin = _color_space_to_linear(space, vals)
            return _from_linear(*lin, _alpha(alpha)) if lin else None
    except (ValueError, ZeroDivisionError):
        return None
    return None


# Colour tokens inside a CSS value (never in selectors: css.py only passes declaration values).
_TOKEN = re.compile(
    r"#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color)\([^()]*\)|\b[a-zA-Z]{3,20}\b")


def find_colors(value: str) -> list[RGBA]:
    """Every colour written in one CSS value (url(...) and var(...) names skipped)."""
    v = re.sub(r"url\([^)]*\)|var\(\s*--[\w-]+", " ", value or "", flags=re.I)
    out = []
    for m in _TOKEN.finditer(v):
        tok = m.group(0)
        if tok[0].isalpha() and "(" not in tok and tok.lower() not in NAMED and tok.lower() != "transparent":
            continue
        c = parse_color(tok)
        if c is not None:
            out.append(c)
    return out


# ---------------------------------------------------------------------------
# conversions


def _linear(c: float) -> float:
    c /= 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _gamma(c: float) -> float:
    c = _clamp(c, 0.0, 1.0)
    return c * 12.92 if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def rgb_to_hsl(r: float, g: float, b: float) -> tuple[float, float, float]:
    r, g, b = r / 255, g / 255, b / 255
    mx, mn = max(r, g, b), min(r, g, b)
    l = (mx + mn) / 2
    if mx == mn:
        return 0.0, 0.0, l * 100
    d = mx - mn
    s = d / (2 - mx - mn) if l > 0.5 else d / (mx + mn)
    if mx == r:
        h = (g - b) / d + (6 if g < b else 0)
    elif mx == g:
        h = (b - r) / d + 2
    else:
        h = (r - g) / d + 4
    return h * 60, s * 100, l * 100


def hsl_to_rgb(h: float, s: float, l: float) -> tuple[int, int, int]:
    h, s, l = (h % 360) / 360, s / 100, l / 100
    if s == 0:
        v = round(l * 255)
        return v, v, v

    def f(t: float) -> float:
        t %= 1
        if t < 1 / 6:
            return p + (q - p) * 6 * t
        if t < 1 / 2:
            return q
        if t < 2 / 3:
            return p + (q - p) * (2 / 3 - t) * 6
        return p

    q = l * (1 + s) if l < 0.5 else l + s - l * s
    p = 2 * l - q
    return round(f(h + 1 / 3) * 255), round(f(h) * 255), round(f(h - 1 / 3) * 255)


# sRGB (D65) <-> XYZ
_M_RGB_XYZ = ((0.4124564, 0.3575761, 0.1804375), (0.2126729, 0.7151522, 0.0721750), (0.0193339, 0.1191920, 0.9503041))
_M_XYZ_RGB = ((3.2404542, -1.5371385, -0.4985314), (-0.9692660, 1.8760108, 0.0415560), (0.0556434, -0.2040259, 1.0572252))
_D65 = (0.95047, 1.0, 1.08883)
_D50 = (0.96422, 1.0, 0.82521)
# Bradford D50 -> D65 (CSS Color 4)
_BRADFORD_50_65 = ((0.9554734527042182, -0.023098536874261423, 0.0632593086610217),
                   (-0.028369706963208136, 1.0099954580058226, 0.021041398966943008),
                   (0.012314001688319899, -0.020507696433477912, 1.3303659366080753))


def _mul(m: tuple, v: tuple[float, float, float]) -> tuple[float, float, float]:
    return (m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2], m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
            m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2])


def _lab_f(t: float) -> float:
    return t ** (1 / 3) if t > 216 / 24389 else (24389 / 27 * t + 16) / 116


def _lab_finv(t: float) -> float:
    return t ** 3 if t ** 3 > 216 / 24389 else (116 * t - 16) / (24389 / 27)


def xyz_to_lab(x: float, y: float, z: float, white=_D65) -> tuple[float, float, float]:
    fx, fy, fz = _lab_f(x / white[0]), _lab_f(y / white[1]), _lab_f(z / white[2])
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def rgb_to_lab(r: float, g: float, b: float) -> tuple[float, float, float]:
    """sRGB 0-255 -> CIELAB (D65 white)."""
    return xyz_to_lab(*_mul(_M_RGB_XYZ, (_linear(r), _linear(g), _linear(b))))


def lab_d50_to_linear(l: float, a: float, b: float) -> tuple[float, float, float]:
    """CSS lab()/lch() (D50) -> linear sRGB."""
    fy = (l + 16) / 116
    xyz = (_lab_finv(fy + a / 500) * _D50[0], _lab_finv(fy) * _D50[1], _lab_finv(fy - b / 200) * _D50[2])
    return _mul(_M_XYZ_RGB, _mul(_BRADFORD_50_65, xyz))


def oklab_to_linear(l: float, a: float, b: float) -> tuple[float, float, float]:
    """Björn Ottosson's OKLab -> linear sRGB."""
    l_ = (l + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m_ = (l - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s_ = (l - 0.0894841775 * a - 1.2914855480 * b) ** 3
    return (4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_,
            -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_,
            -0.0041960863 * l_ - 0.7034186147 * m_ + 1.7076147010 * s_)


_P3_XYZ = ((0.4865709486482162, 0.26566769316909306, 0.1982172852343625),
           (0.2289745640697488, 0.6917385218365064, 0.079286914093745),
           (0.0, 0.04511338185890264, 1.043944368900976))


def _color_space_to_linear(space: str, v: list[float]) -> tuple[float, float, float] | None:
    if space == "srgb":
        return tuple(_linear(c * 255) for c in v)                   # type: ignore[return-value]
    if space == "srgb-linear":
        return v[0], v[1], v[2]
    if space == "display-p3":
        lin = tuple(_linear(c * 255) for c in v)
        return _mul(_M_XYZ_RGB, _mul(_P3_XYZ, lin))                 # type: ignore[arg-type]
    if space in ("xyz", "xyz-d65"):
        return _mul(_M_XYZ_RGB, (v[0], v[1], v[2]))
    if space == "xyz-d50":
        return _mul(_M_XYZ_RGB, _mul(_BRADFORD_50_65, (v[0], v[1], v[2])))
    return None


def delta_e2000(lab1: tuple[float, float, float], lab2: tuple[float, float, float]) -> float:
    """CIEDE2000 colour difference (kL = kC = kH = 1)."""
    l1, a1, b1 = lab1
    l2, a2, b2 = lab2
    c1, c2 = math.hypot(a1, b1), math.hypot(a2, b2)
    cbar = (c1 + c2) / 2
    g = 0.5 * (1 - math.sqrt(cbar ** 7 / (cbar ** 7 + 25 ** 7)))
    a1p, a2p = (1 + g) * a1, (1 + g) * a2
    c1p, c2p = math.hypot(a1p, b1), math.hypot(a2p, b2)
    h1p = math.degrees(math.atan2(b1, a1p)) % 360 if (a1p or b1) else 0.0
    h2p = math.degrees(math.atan2(b2, a2p)) % 360 if (a2p or b2) else 0.0
    dlp = l2 - l1
    dcp = c2p - c1p
    if c1p * c2p == 0:
        dhp = 0.0
    else:
        dhp = h2p - h1p
        if dhp > 180:
            dhp -= 360
        elif dhp < -180:
            dhp += 360
    dHp = 2 * math.sqrt(c1p * c2p) * math.sin(math.radians(dhp) / 2)
    lbar = (l1 + l2) / 2
    cbarp = (c1p + c2p) / 2
    if c1p * c2p == 0:
        hbarp = h1p + h2p
    elif abs(h1p - h2p) <= 180:
        hbarp = (h1p + h2p) / 2
    elif h1p + h2p < 360:
        hbarp = (h1p + h2p + 360) / 2
    else:
        hbarp = (h1p + h2p - 360) / 2
    t = (1 - 0.17 * math.cos(math.radians(hbarp - 30)) + 0.24 * math.cos(math.radians(2 * hbarp))
         + 0.32 * math.cos(math.radians(3 * hbarp + 6)) - 0.20 * math.cos(math.radians(4 * hbarp - 63)))
    dtheta = 30 * math.exp(-(((hbarp - 275) / 25) ** 2))
    rc = 2 * math.sqrt(cbarp ** 7 / (cbarp ** 7 + 25 ** 7))
    sl = 1 + (0.015 * (lbar - 50) ** 2) / math.sqrt(20 + (lbar - 50) ** 2)
    sc = 1 + 0.045 * cbarp
    sh = 1 + 0.015 * cbarp * t
    rt = -math.sin(math.radians(2 * dtheta)) * rc
    return math.sqrt((dlp / sl) ** 2 + (dcp / sc) ** 2 + (dHp / sh) ** 2 + rt * (dcp / sc) * (dHp / sh))


# ---------------------------------------------------------------------------
# contrast (WCAG 2.x)


def luminance(c: RGBA) -> float:
    def ch(v: int) -> float:
        s = v / 255
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(c.r) + 0.7152 * ch(c.g) + 0.0722 * ch(c.b)


def contrast(fg: RGBA, bg: RGBA) -> float:
    """The WCAG contrast ratio of fg on bg (fg's alpha composited over bg; bg taken as opaque)."""
    bg = RGBA(bg.r, bg.g, bg.b, 1.0) if bg.a >= 0.999 else bg.over(RGBA(255, 255, 255))
    if fg.a < 0.999:
        fg = fg.over(bg)
    l1, l2 = luminance(fg), luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def wcag(ratio: float) -> dict[str, bool]:
    """AA (normal text 4.5), AA Large (3), AAA (7)."""
    return {"aa": ratio >= 4.5, "aa_large": ratio >= 3.0, "aaa": ratio >= 7.0}


def readable_on(c: RGBA) -> str:
    """'#000000' or '#ffffff': whichever reads better on c (for hex labels on swatches)."""
    return "#000000" if contrast(RGBA(0, 0, 0), c) >= contrast(RGBA(255, 255, 255), c) else "#ffffff"


# ---------------------------------------------------------------------------
# palette: merging and roles


ROLES = ("background", "surface", "text", "muted text", "accent", "border", "other")
USES = ("background", "text", "border", "fill", "gradient", "shadow", "outline", "decoration", "css")


@dataclass
class Swatch:
    """One palette colour and everything known about how the page uses it."""
    color: RGBA
    area: float = 0.0                     # px² of the page it covers as a background (Deep scan)
    text: float = 0.0                     # characters of text drawn in it (Deep scan)
    count: int = 0                        # times it is written in the CSS (Quick scan)
    uses: dict[str, float] = field(default_factory=dict)    # use -> weight
    where: dict[str, float] = field(default_factory=dict)   # "buttons", "links", "headings" ... -> weight
    names: list[str] = field(default_factory=list)          # CSS custom properties holding it
    sources: set[str] = field(default_factory=set)          # "deep" | "css"
    role: str = "other"

    def weight(self, page_area: float) -> float:
        area = self.area / page_area if page_area else 0.0
        return area + 0.25 * self.text_share + 0.002 * self.count + 0.01 * sum(
            v for k, v in self.uses.items() if k in ("border", "fill", "gradient", "outline", "decoration"))

    text_share: float = 0.0


def merge(swatches: Iterable[Swatch], page_area: float, de: float = MERGE_DE) -> list[Swatch]:
    """Near-duplicates (ΔE2000 < de, alpha within 0.1) become one swatch; the heavier colour is kept."""
    ordered = sorted(swatches, key=lambda s: -s.weight(page_area))
    out: list[Swatch] = []
    labs: list[tuple[float, float, float]] = []
    for s in ordered:
        if s.color.a <= 0.01:
            continue                                         # fully transparent: not a colour
        lab = s.color.lab()
        for i, o in enumerate(out):
            if abs(o.color.a - s.color.a) <= 0.1 and delta_e2000(labs[i], lab) < de:
                o.area += s.area
                o.text += s.text
                o.text_share += s.text_share
                o.count += s.count
                for k, v in s.uses.items():
                    o.uses[k] = o.uses.get(k, 0) + v
                for k, v in s.where.items():
                    o.where[k] = o.where.get(k, 0) + v
                for n in s.names:
                    if n not in o.names:
                        o.names.append(n)
                o.sources |= s.sources
                break
        else:
            out.append(Swatch(s.color, s.area, s.text, s.count, dict(s.uses), dict(s.where), list(s.names),
                              set(s.sources), text_share=s.text_share))
            labs.append(lab)
    return out


def chroma(c: RGBA) -> float:
    _l, a, b = c.lab()
    return math.hypot(a, b)


def guess_roles(swatches: list[Swatch], page_area: float, text_hint: RGBA | None = None) -> None:
    """Background, surface, text, muted text, accent (brand), border: set on each swatch.
    text_hint: the colour of the page's body text (Deep scan), which is the text colour when it is in the palette."""
    if not swatches:
        return
    def use(s: Swatch, k: str) -> float:
        return s.uses.get(k, 0.0)
    # Measured (Deep): the largest area / the most text. Counted in CSS (Quick): what html/body set wins,
    # then a quiet (low-chroma) colour over a saturated one, then how often it is written.
    bg_sorted = sorted((s for s in swatches if s.area > 0 or use(s, "background") > 0),
                       key=lambda s: (-s.area, -(1 if s.where.get("body") and use(s, "background") else 0),
                                      chroma(s.color) >= 25, -use(s, "background")))
    text_sorted = sorted((s for s in swatches if s.text > 0 or use(s, "text") > 0),
                         key=lambda s: (-s.text, -(1 if s.where.get("body") and use(s, "text") else 0),
                                        chroma(s.color) >= 25, -use(s, "text")))
    main_bg = bg_sorted[0] if bg_sorted else None
    main_text = next((s for s in text_sorted if s is not main_bg), None)
    if text_hint is not None and text_hint.a > 0.5:
        hl = text_hint.lab()
        hinted = next((s for s in text_sorted if s is not main_bg and delta_e2000(s.color.lab(), hl) < MERGE_DE), None)
        main_text = hinted or main_text
    for s in swatches:
        c = chroma(s.color)
        bgw = s.area / page_area if page_area and s.area else 0.0
        tw = use(s, "text") + s.text_share
        bw = use(s, "border") + use(s, "outline")
        saturated = c >= 25
        if s is main_bg:
            s.role = "background"
        elif s is main_text:
            s.role = "text"
        elif saturated and (s.where.get("buttons") or s.where.get("links") or use(s, "fill") or
                            use(s, "gradient") or bgw < 0.25):
            s.role = "accent"
        elif use(s, "background") or bgw > 0:
            s.role = "surface" if not saturated else "accent"
        elif tw > 0:
            s.role = "muted text" if not saturated else "accent"
        elif bw > 0:
            s.role = "border"
        elif saturated:
            s.role = "accent"
        else:
            s.role = "other"
    # Mostly a border (and not much else): a border colour.
    for s in swatches:
        if s.role in ("surface", "other") and use(s, "border") > 2 * (use(s, "background") + use(s, "text")) \
                and chroma(s.color) < 25:
            s.role = "border"


def sort_palette(swatches: list[Swatch], page_area: float) -> list[Swatch]:
    order = {r: i for i, r in enumerate(ROLES)}
    return sorted(swatches, key=lambda s: (order.get(s.role, 99), -s.weight(page_area)))


def swatch_public(s: Swatch, page_area: float) -> dict[str, Any]:
    c = s.color
    where = [k for k, _v in sorted(s.where.items(), key=lambda kv: -kv[1])][:4]
    uses = [k for k, _v in sorted(s.uses.items(), key=lambda kv: -kv[1]) if k in USES and k != "css"][:4]
    return {"hex": c.hex, "rgb": c.css_rgb(), "hsl": c.css_hsl(), "alpha": c.a, "role": s.role,
            "share": round(s.area / page_area, 4) if page_area and s.area else None,
            "count": s.count, "uses": uses, "where": where, "vars": s.names[:6],
            "sources": sorted(s.sources), "label": readable_on(c.over(RGBA(255, 255, 255)) if c.a < 1 else c)}
