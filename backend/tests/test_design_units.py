"""The Design Ripper's pure parts (colours, CSS, fonts, font files, exports, rules)."""
from __future__ import annotations

import importlib.util
import json
import struct
from collections import Counter
from pathlib import Path

import pytest

from magpie.design import color as C
from magpie.design import css as S
from magpie.design import export as E
from magpie.design import fontfile, fonts as F, page as P, report as R, stack
from tests import font_fixture as FF

ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# colours


@pytest.mark.parametrize("text,want", [
    ("#f00", (255, 0, 0, 1.0)), ("#F00a", (255, 0, 0, 0.667)), ("#3366cc", (51, 102, 204, 1.0)),
    ("#3366cc80", (51, 102, 204, 0.502)), ("rgb(255, 0, 0)", (255, 0, 0, 1.0)),
    ("rgba(255,0,0,.5)", (255, 0, 0, 0.5)), ("rgb(255 0 0 / 50%)", (255, 0, 0, 0.5)),
    ("rgb(100% 0% 0%)", (255, 0, 0, 1.0)), ("rgba(0 0 0 / 0.25)", (0, 0, 0, 0.25)),
    ("hsl(120, 100%, 50%)", (0, 255, 0, 1.0)), ("hsla(240 100% 50% / .5)", (0, 0, 255, 0.5)),
    ("hsl(0.5turn 100% 50%)", (0, 255, 255, 1.0)), ("hsl(3.14159rad, 100%, 50%)", (0, 255, 255, 1.0)),
    ("RebeccaPurple", (102, 51, 153, 1.0)), ("white", (255, 255, 255, 1.0)), ("transparent", (0, 0, 0, 0.0)),
    ("hwb(0 0% 0%)", (255, 0, 0, 1.0)), ("color(srgb 1 0 0)", (255, 0, 0, 1.0)),
    ("oklch(62.8% 0.2577 29.23)", (255, 0, 0, 1.0)), ("oklab(1 0 0)", (255, 255, 255, 1.0)),
    ("lab(54.29% 80.8 69.89)", (255, 0, 0, 1.0)),
])
def test_parse_every_syntax(text, want):
    c = C.parse_color(text)
    assert c is not None, text
    assert abs(c.r - want[0]) <= 1 and abs(c.g - want[1]) <= 1 and abs(c.b - want[2]) <= 1, (text, c)
    assert abs(c.a - want[3]) < 0.01


@pytest.mark.parametrize("text", ["currentColor", "inherit", "var(--x)", "#12", "#12345", "rgb(1,2)", "nonsense",
                                  "calc(1px)", "", None])
def test_parse_refuses(text):
    assert C.parse_color(text) is None


def test_find_colors_only_in_values():
    found = C.find_colors("1px solid #ccc, 0 0 4px rgba(0,0,0,.2) url(#abc) var(--red) red")
    assert [c.hex for c in found] == ["#cccccc", "#00000033", "#ff0000"]


def test_formats():
    c = C.parse_color("#336699")
    assert c.css_rgb() == "rgb(51 102 153)"
    assert c.css_hsl() == "hsl(210 50% 40%)"
    assert C.parse_color("rgba(51,102,153,.5)").hex == "#33669980"


# Sharma, Wu & Dalal (2005), the CIEDE2000 test data (pairs 1, 7, 17, 25, 33).
@pytest.mark.parametrize("lab1,lab2,de", [
    ((50.0, 2.6772, -79.7751), (50.0, 0.0, -82.7485), 2.0425),
    ((50.0, 0.0, 0.0), (50.0, -1.0, 2.0), 2.3669),
    ((50.0, 2.5, 0.0), (73.0, 25.0, -18.0), 27.1492),
    ((60.2574, -34.0099, 36.2677), (60.4626, -34.1751, 39.4387), 1.2644),
    ((2.0776, 0.0795, -1.135), (0.9033, -0.0636, -0.5514), 0.9082),
])
def test_delta_e2000_sharma(lab1, lab2, de):
    assert C.delta_e2000(lab1, lab2) == pytest.approx(de, abs=1e-4)


def test_lab_of_white_and_red():
    assert C.rgb_to_lab(255, 255, 255) == pytest.approx((100.0, 0.0, 0.0), abs=0.01)
    assert C.rgb_to_lab(255, 0, 0) == pytest.approx((53.24, 80.09, 67.20), abs=0.05)


def test_wcag_contrast():
    grey, white = C.parse_color("#777"), C.parse_color("#fff")
    assert round(C.contrast(grey, white), 2) == 4.48
    assert C.wcag(4.48) == {"aa": False, "aa_large": True, "aaa": False}
    assert round(C.contrast(C.parse_color("#000"), white), 1) == 21.0
    assert C.readable_on(C.parse_color("#5aa0f0")) == "#000000"
    assert C.readable_on(C.parse_color("#1a1a2e")) == "#ffffff"


def test_merge_and_roles_on_a_fixture_page():
    area = 1000.0 * 3000
    sw = [
        C.Swatch(C.parse_color("#ffffff"), area=2_400_000, uses={"background": 80}),
        C.Swatch(C.parse_color("#fefefe"), area=100_000, uses={"background": 3}),            # merges into white
        C.Swatch(C.parse_color("#f4f4f6"), area=400_000, uses={"background": 13}),
        C.Swatch(C.parse_color("#222222"), text=5000, uses={"text": 80}, text_share=0.8),
        C.Swatch(C.parse_color("#777777"), text=900, uses={"text": 15}, text_share=0.15),
        C.Swatch(C.parse_color("#1e6fd9"), area=30_000, text=200, uses={"background": 1, "text": 3},
                 where={"buttons": 4, "links": 9}, text_share=0.04),
        C.Swatch(C.parse_color("#dddddd"), uses={"border": 40}),
        C.Swatch(C.parse_color("rgba(0,0,0,0)"), area=999_999),                               # transparent: dropped
    ]
    merged = C.merge(sw, area)
    hexes = [s.color.hex for s in merged]
    assert "#fefefe" not in hexes and "#00000000" not in hexes and len(merged) == 6
    C.guess_roles(merged, area)
    roles = {s.color.hex: s.role for s in merged}
    assert roles == {"#ffffff": "background", "#f4f4f6": "surface", "#222222": "text", "#777777": "muted text",
                     "#1e6fd9": "accent", "#dddddd": "border"}
    white = next(s for s in merged if s.color.hex == "#ffffff")
    assert white.area == 2_500_000
    order = [s.role for s in C.sort_palette(merged, area)]
    assert order == ["background", "surface", "text", "muted text", "accent", "border"]
    pub = C.swatch_public(white, area)
    assert pub["share"] == pytest.approx(0.8333, abs=1e-3) and pub["label"] == "#000000"


# ---------------------------------------------------------------------------
# CSS

FIXTURE_CSS = """
@charset "utf-8";
:root { --brand: #1e6fd9; --ink: #222; --space-2: 8px; --font-sans: "Inter", system-ui, sans-serif; --radius: 6px;
        --accent: var(--brand); }
html { font-size: 16px; }
body { font-family: var(--font-sans); color: var(--ink); background: #fff; line-height: 1.6; margin: 0; }
h1, .title { font: 800 3.5rem/1.1 "Playfair Display", Georgia, serif; color: #111; }
h2 { font-family: 'Playfair Display', serif; font-size: 40px; font-weight: 700; }
a { color: var(--accent); text-decoration-color: #1e6fd955; }
.btn, button { background-color: #1e6fd9; color: white; border-radius: var(--radius); padding: 8px 16px;
               box-shadow: 0 1px 2px rgba(0,0,0,.08), 0 4px 12px rgba(0,0,0,.12); }
.card { border: 1px solid #ddd; border-radius: 12px; padding: 24px; margin-bottom: 24px; }
.hero { background-image: linear-gradient(135deg, #1e6fd9 0%, rgb(120 60 220) 100%); }
.container { max-width: 1200px; margin: 0 auto; padding: 0 16px; gap: 16px; }
@media (min-width: 768px) { .container { padding: 0 24px; } h1 { font-size: 4rem; } }
@media screen and (max-width: 47.9375em) { .nav { display: none; } }
@media (width >= 1024px) { .grid { gap: 32px; } }
@font-face { font-family: "Inter"; src: url(/fonts/inter.woff2) format("woff2"), url("/fonts/inter.woff") format("woff");
             font-weight: 100 900; font-display: swap; }
@font-face { font-family: font_0; src: local("x"), url(https://cdn.example.com/f0.woff2); font-weight: bold; }
@keyframes spin { from { color: #abcdef; } to { color: #fedcba; } }
.selector-red { content: "{ not a brace }"; }
"""


def test_css_analyze_fixture():
    f = S.analyze([(FIXTURE_CSS, "https://example.com/css/site.css")])
    assert f.tokens["--brand"] == "#1e6fd9" and f.tokens["--accent"] == "var(--brand)"
    brand = f.colors["#1e6fd9"]
    assert brand.names == ["--brand"] and brand.uses.get("background") and brand.uses.get("gradient")
    assert "buttons" in brand.where and "links" in brand.where           # a { color: var(--accent) } resolved
    assert "#abcdef" not in f.colors                                     # keyframes skipped
    assert f.colors["#dddddd"].uses == {"border": 1}
    assert f.breakpoints == Counter({("min", 768): 1, ("max", 767): 1, ("min", 1024): 1})
    assert f.max_widths == Counter({1200: 1})
    assert f.spacing[16] >= 3 and f.spacing[24] >= 2 and f.spacing[8] >= 1
    assert f.radii["12px"] == 1 and f.radii["var(--radius)"] == 1
    assert f.gradients.most_common(1)[0][0].startswith("linear-gradient(135deg, #1e6fd9")
    assert "0 1px 2px rgba(0,0,0,.08)" in f.shadows.most_common(1)[0][0]
    assert f.type["h1"]["font-weight"] == "800" and f.type["h1"]["font-size"] == "3.5rem"
    assert f.type["h1"]["font-family"].startswith('"Playfair Display"')
    assert f.type["h2"]["font-size"] == "40px"
    assert f.type["body"]["font-family"].startswith('"Inter"')         # var() resolved
    inter, f0 = f.font_faces
    assert inter.family == "Inter" and inter.weight == "100 900" and inter.display == "swap"
    assert inter.src == [("https://example.com/fonts/inter.woff2", "woff2"), ("https://example.com/fonts/inter.woff", "woff")]
    assert f0.family == "font_0" and f0.local == ["x"] and f0.src == [("https://cdn.example.com/f0.woff2", "woff2")]


def test_css_walker_survives_bad_css():
    out = list(S.rules("a { color: red; } } } b { color: blue; " + "{" * 50))
    assert out[0][1] == "a" and ("color", "red") in out[0][2]


@pytest.mark.parametrize("url,want", [
    ("https://fonts.googleapis.com/css2?family=Open+Sans:ital,wght@0,400;0,800;1,400&family=Lato&display=swap",
     [("Open Sans", [400, 800], True), ("Lato", [400], False)]),
    ("https://fonts.googleapis.com/css2?family=Inter:wght@300..700", [("Inter", [300, 400, 500, 600, 700], False)]),
    ("https://fonts.googleapis.com/css?family=Roboto:400,700italic|Playfair+Display",
     [("Roboto", [400, 700], True), ("Playfair Display", [400], False)]),
    ("https://evil.example/css2?family=Open+Sans", []),
])
def test_google_css_links(url, want):
    assert S.google_css_families(url) == want


def test_font_shorthand_and_family_names():
    assert S.font_shorthand('italic 700 16px/1.5 "Inter", sans-serif') == {
        "font-size": "16px", "font-family": '"Inter", sans-serif', "line-height": "1.5", "font-style": "italic",
        "font-weight": "700"}
    assert S.family_names('"Open Sans", Arial, sans-serif') == ["Open Sans", "Arial", "sans-serif"]
    assert S.family_names("var(--x), serif") == ["serif"]


def test_token_groups():
    assert S.token_group("--brand", "#1e6fd9") == "color"
    assert S.token_group("--space-2", "8px") == "size"
    assert S.token_group("--font-sans", '"Inter", system-ui') == "font"
    assert S.token_group("--ease", "cubic-bezier(.2,0,0,1)") == "other"


# ---------------------------------------------------------------------------
# font files


def test_font_files_ttf_otf_woff_woff2():
    t = FF.tables(variable=(300, 400, 800))
    for data, fmt in ((FF.sfnt(t), "ttf"), (FF.sfnt(t, otf=True), "otf"), (FF.woff(t), "woff"),
                      (FF.woff2(t), "woff2")):
        info = fontfile.read(data)
        assert info.format == fmt
        assert info.family == "Playfair Display" and info.style == "Bold"
        assert info.names["manufacturer"] == "Test Foundry" and info.names["designer"] == "A. Designer"
        assert info.names["license_url"] == "https://openfontlicense.org" and info.names["version"] == "Version 1.100"
        assert info.weight_class == 700 and info.vendor == "TEST" and not info.italic
        assert info.weight_range == (300, 800)


def test_renamed_font_keeps_its_real_name_and_typographic_family_wins():
    t = FF.tables(family="Lato Black", style="Regular", weight=900, extra={16: "Lato", 17: "Black"}, mac_family="Mac Name")
    info = fontfile.read(FF.woff2(t))
    assert info.family == "Lato" and info.style == "Black" and info.public()["weight_class"] == 900


def test_damaged_fonts_are_refused():
    good = FF.woff2()
    for bad in (b"", b"nope" * 10, good[:30], good[:60], FF.woff()[:50], b"wOF2" + b"\xff" * 60,
                FF.sfnt()[:20]):
        with pytest.raises(fontfile.FontError):
            fontfile.read(bad)
    huge = b"\x00\x01\x00\x00" + b"\0" * (fontfile.MAX_FILE + 1)
    with pytest.raises(fontfile.FontError):
        fontfile.read(huge)
    assert fontfile.sniff(b"wOF2...") == "woff2" and fontfile.sniff(b"<svg") is None


# ---------------------------------------------------------------------------
# fonts: names, sources, links, the Google list


def test_weight_names():
    assert [F.weight_name(w) for w in (100, 200, 300, 400, 500, 600, 700, 800, 900)] == [
        "Thin", "Extra Light", "Light", "Regular", "Medium", "Semi Bold", "Bold", "Extra Bold", "Black"]
    assert F.weight_name(650) == "Semi Bold" and F.weight_label(800) == "Extra Bold (800)"
    assert F.parse_weight("bold") == 700 and F.parse_weight("normal") == 400 and F.parse_weight("x") is None
    assert F.weight_range("300 800") == (300, 800) and F.weight_range("400") is None


def test_google_list_loads_and_matches():
    doc = json.loads(F.GOOGLE_FILE.read_text(encoding="utf-8"))
    assert doc["count"] == len(doc["families"]) > 1000 and doc["source"] == "https://fonts.google.com/metadata/fonts"
    assert F.google_lookup("open sans")["family"] == "Open Sans"
    assert F.google_lookup("OpenSans")["family"] == "Open Sans"
    assert F.google_lookup("open-sans")["family"] == "Open Sans"
    assert F.google_lookup("Lato Bold")["family"] == "Lato"
    assert F.google_lookup("PLAYFAIR DISPLAY")["category"] == "serif"
    assert F.google_lookup("Segoe UI") is None and F.google_lookup("") is None


def test_update_script_shape_check(monkeypatch):
    spec = importlib.util.spec_from_file_location("ugf", ROOT / "scripts" / "update_google_fonts.py")
    ugf = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ugf)
    monkeypatch.setattr(ugf, "MIN_FAMILIES", 2)
    sample = ")]}'\n" + json.dumps({"familyMetadataList": [
        {"family": "Inter", "category": "Sans Serif", "fonts": {"400": {}, "700": {}}, "axes": [{"tag": "wght", "min": 100, "max": 900}]},
        {"family": "Lora", "category": "Serif", "fonts": {"400": {}, "400i": {}}},
    ]})
    fams = ugf.parse(sample)
    assert fams == [{"family": "Inter", "category": "sans-serif", "weights": [100, 200, 300, 400, 500, 600, 700, 800, 900],
                     "italic": False}, {"family": "Lora", "category": "serif", "weights": [400], "italic": True}]
    text = ugf.dumps(ugf.document(fams, "2026-12-20"))
    assert json.loads(text)["count"] == 2 and text.count("\n") == 4
    for broken in ("not json", json.dumps({"families": []}), json.dumps({"familyMetadataList": [{"family": "X"}]}),
                   json.dumps({"familyMetadataList": [{"family": "X", "category": "Weird", "fonts": {"400": {}}}]}),
                   json.dumps({"familyMetadataList": [{"family": "X", "category": "Serif", "fonts": {"bold": {}}}]})):
        with pytest.raises(ugf.ShapeError):
            ugf.parse(broken)
    monkeypatch.setattr(ugf, "MIN_FAMILIES", 1000)
    with pytest.raises(ugf.ShapeError):
        ugf.parse(sample)                                         # far too few families


def test_sources_and_links_never_from_the_page():
    assert F.classify("Open Sans", {"google"}, True) == "google"
    assert F.classify("Open Sans", set(), True) == "google"            # self-hosted copy of a Google Font
    assert F.classify("Proxima Nova", {"adobe"}, True) == "adobe"
    assert F.classify("Satoshi", {"fontshare"}, True) == "fontshare"
    assert F.classify("Segoe UI", set(), False) == "system"
    assert F.classify("Brand Sans", set(), True) == "self"
    assert F.classify("Mystery", set(), False) == "unknown"
    assert F.classify("sans-serif", set(), False) == "generic"
    assert F.official_link("open sans", "google") == ("https://fonts.google.com/specimen/Open+Sans", "Google Fonts")
    assert F.official_link("Proxima Nova", "adobe")[0] == "https://fonts.adobe.com/search?query=Proxima%20Nova"
    assert F.official_link("General Sans", "fontshare")[0] == "https://www.fontshare.com/fonts/general-sans"
    assert F.official_link('x"><script>', "fontshare")[0] == "https://www.fontshare.com/fonts/x-script"
    assert F.official_link("Brand Sans", "self") is None and F.official_link("Arial", "system") is None
    assert F.official_link("Mystery", "unknown") is None
    assert F.host_source("https://fonts.gstatic.com/s/x.woff2") == "google"
    assert F.host_source("https://use.typekit.net/af/x") == "adobe"
    assert F.host_source("https://fonts.gstatic.com.evil.test/x") is None


# ---------------------------------------------------------------------------
# exports


def _report() -> dict:
    page = P.read_page('<html><head><title>Fixture studio</title><meta name="theme-color" content="#1e6fd9">'
                       '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Playfair+Display:wght@700;800">'
                       '</head><body><header><a href="/"><img src="/logo.svg" alt="Studio logo"></a></header>'
                       '<p style="color:#333">Hi</p></body></html>', "https://example.com/")
    facts = S.analyze([(FIXTURE_CSS, "https://example.com/css/site.css"), (P.inline_css(page), "https://example.com/")])
    inp = R.Inputs(url="https://example.com/", page=page, css=facts, modes=["quick"],
                   image_colors={"logo": [(C.parse_color("#1e6fd9"), 0.6), (C.parse_color("#111111"), 0.4)]})
    return R.build(inp)


def test_report_from_quick_scan():
    rep = _report()
    pal = rep["palette"]
    assert not pal["measured"] and pal["colors"][0]["role"] in ("background", "surface", "text", "accent")
    brand = next(c for c in pal["colors"] if c["hex"] == "#1e6fd9")
    assert brand["role"] == "accent" and "--brand" in brand["vars"]
    roles = {r["role"]: r for r in rep["fonts"]["roles"]}
    assert roles["h1"]["family"] == "Playfair Display" and roles["h1"]["weight"] == 800 and roles["h1"]["size_px"] == 56
    assert roles["body"]["family"] == "Inter" and roles["body"]["line_height"] == 1.6
    fams = {f["family"]: f for f in rep["fonts"]["families"]}
    assert fams["Playfair Display"]["source"] == "google" and fams["Playfair Display"]["link"].endswith("/Playfair+Display")
    assert fams["Inter"]["source"] == "google" and fams["Inter"]["variable"] == [100, 900]
    assert fams["font_0"]["source"] == "self" and fams["font_0"]["link"] == ""
    assert rep["fonts"]["summary"][0] == "Headings (h1): Playfair Display, Extra Bold (800), 56 px / 1.1"
    assert rep["layout"]["max_width"] == 1200 and {"kind": "min", "px": 768, "count": 1} in rep["layout"]["breakpoints"]
    assert rep["brand"]["theme_colors"] == ["#1e6fd9"]
    assert rep["tokens"]["color"][0]["name"] == "--brand"
    accent = next(t for t in rep["tokens"]["color"] if t["name"] == "--accent")
    assert accent["value"] == "#1e6fd9" and accent["raw"] == "var(--brand)"
    assert any(c["role"] == "body" for c in rep["contrast"])
    assert rep["palette"]["images"]["logo"][0]["hex"] == "#1e6fd9"


def test_report_with_deep_data_weights_by_area():
    inp = R.Inputs(url="https://example.com/", css=S.analyze([(FIXTURE_CSS, "https://example.com/a.css")]),
                   deep={"page": {"w": 1000, "h": 2000}, "elements": 50,
                         "colors": [{"c": "rgb(255, 255, 255)", "bg": 1_500_000}, {"c": "rgb(34, 34, 34)", "text": 4000},
                                    {"c": "rgb(30, 111, 217)", "bg": 40_000, "text": 120, "where": {"buttons": 3}},
                                    {"c": "rgb(244, 244, 246)", "bg": 460_000}],
                         "roles": {"h1": {"family": "Playfair Display", "how": "webfont", "stack": '"Playfair Display", serif',
                                          "weight": "800", "size": 56, "line_height": "61.6px", "color": "rgb(17, 17, 17)",
                                          "bg": "rgb(255, 255, 255)"},
                                   "body": {"family": "Inter", "how": "webfont", "weight": "400", "size": 16,
                                            "line_height": "25.6px", "color": "rgb(119, 119, 119)", "bg": "rgb(255, 255, 255)"}},
                         "faces": [{"family": "Inter", "weight": "100 900", "style": "normal", "status": "loaded"}],
                         "vars": {"--brand": "#1e6fd9"}})
    rep = R.build(inp)
    rows = rep["palette"]["colors"]
    white = next(c for c in rows if c["hex"] == "#ffffff")
    assert white["role"] == "background" and white["share"] == 0.75 and white["in_use"]
    assert not next(c for c in rows if c["hex"] == "#dddddd")["in_use"]       # only in the CSS
    body = next(c for c in rep["contrast"] if c["role"] == "body")
    assert body["ratio"] == 4.48 and body["aa_large"] and not body["aa"] and not body["pass"]
    assert rep["fonts"]["measured"] and rep["fonts"]["roles"][0]["line_height"] == 1.1


def test_type_scale_ratio():
    rows = [{"role": "h1", "label": "", "size_px": 48.83, "size_rem": 3.05}, {"role": "h2", "label": "", "size_px": 39.06, "size_rem": 2.44},
            {"role": "h3", "label": "", "size_px": 31.25, "size_rem": 1.95}, {"role": "h4", "label": "", "size_px": 25, "size_rem": 1.56},
            {"role": "body", "label": "", "size_px": 16, "size_rem": 1}]
    ts = R.type_scale(rows)
    assert ts["ratio_name"] == "Major Third" and 1.2 < ts["ratio"] < 1.3


def test_body_text_colour_wins_the_text_role():
    page = C.parse_color("#fffefa"); sage = C.parse_color("#8a998d"); pink = C.parse_color("#ddb1ce")
    def sw(c, area, text):
        return C.Swatch(c, area=area, text=text, uses={"background": area / 10, "text": text}, where={}, sources={"deep"},
                        text_share=text / 400)
    def roles(hint):
        s = [sw(page, 500, 75), sw(sage, 200, 134), sw(pink, 250, 242)]
        C.guess_roles(s, 1000, text_hint=hint)
        return {x.color.hex: x.role for x in s}
    assert roles(None)["#ddb1ce"] == "text"                          # most characters wins without a hint
    assert roles(sage)["#8a998d"] == "text" and roles(sage)["#ddb1ce"] != "text"
    assert roles(C.parse_color("#123456"))["#ddb1ce"] == "text"      # a hint not in the palette changes nothing


def test_one_heading_size_has_no_scale_ratio():
    rows = [{"role": "h1", "label": "Heading 1", "size_px": 56, "size_rem": 3.5},
            {"role": "body", "label": "Body text", "size_px": 16, "size_rem": 1}]
    assert R.type_scale(rows)["ratio"] is None
    rows[0]["size_px"] = 20
    assert R.type_scale(rows)["ratio"] == 1.25


def test_ase_byte_layout_and_round_trip():
    rep = _report()
    data = E.ase(rep, "example.com")
    assert data[:4] == b"ASEF" and struct.unpack_from(">HH", data, 4) == (1, 0)
    n = struct.unpack_from(">I", data, 8)[0]
    kind, length = struct.unpack_from(">HI", data, 12)
    assert kind == 0xC001
    nlen = struct.unpack_from(">H", data, 18)[0]
    assert length == 2 + 2 * nlen and data[18 + 2 * nlen:20 + 2 * nlen] == b"\x00\x00"
    items = E.read_ase(data)
    assert len(items) == n
    colors = [v for k, v in items if k == "color"]
    groups = [v for k, v in items if k == "group"]
    assert sum(1 for k, _ in items if k == "end") == len(groups)
    named = E.named_colors(rep)
    assert len(colors) == len(named)
    want = {c["hex"][:7] for _g, _n, c in named}
    for name, (r, g, b) in colors:
        hx = "#%02x%02x%02x" % (round(r * 255), round(g * 255), round(b * 255))
        assert hx in want and name.endswith(hx)
    assert "example.com Logo" in groups


def test_gpl_css_json_text():
    rep = _report()
    g = E.gpl(rep, "example.com")
    assert g.startswith("GIMP Palette\nName: example.com\nColumns: 8\n#\n")
    assert " 30 111 217\t" in g
    css = E.css(rep, "https://example.com/")
    assert css.splitlines()[1] == ":root {" and css.rstrip().endswith("}")
    assert "--font-heading: \"Playfair Display\"" in css and "--text-h1: 3.5rem;" in css
    assert "--content-max-width: 1200px;" in css
    assert list(S.rules(css))                                        # it is CSS
    assert "from https://example.com/ on" in css.splitlines()[0]      # the link is kept whole
    sneaky = E.css(rep, "https://x.org/a*/b{color:red}/*")           # a page link can't end the comment
    assert sneaky.splitlines()[0].count("*/") == 1 and sneaky.splitlines()[1] == ":root {"
    doc = json.loads(E.json_doc(rep, "https://example.com/", "Fixture studio"))
    assert doc["made_by"] == "MAGPIE Design Ripper" and doc["palette"] == rep["palette"]
    t = E.text(rep, "https://example.com/", "Fixture studio")
    assert t.startswith("Design of Fixture studio (https://example.com/)") and "Headings (h1): Playfair Display" in t


# ---------------------------------------------------------------------------
# page facts and "built with"


def test_page_facts_and_logo_guess():
    html = ('<html lang="en"><head><title>Studio | Mae</title><meta name="generator" content="WordPress 6.6">'
            '<meta property="og:site_name" content="Mae Studio"><meta property="og:image" content="/og.png">'
            '<link rel="icon" href="/favicon.ico"><link rel="mask-icon" href="/m.svg" color="#ff0066">'
            '<link rel="preload" as="font" href="/f.woff2"><style>body{color:red}</style>'
            '<script src="/wp-includes/js/jquery/jquery.min.js"></script></head>'
            '<body><header class="site-header"><div class="site-logo"><svg viewBox="0 0 10 10"><path d="M0 0h10v10z" fill="#123456"/></svg></div>'
            '</header><img src="/hero.jpg"><div class="text-sm md:p-4 bg-blue-500" style="padding:4px"></div></body></html>')
    p = P.read_page(html, "https://mae.example/")
    assert p.title == "Studio | Mae" and p.site_name == "Mae Studio" and p.lang == "en"
    assert p.og_image == "https://mae.example/og.png" and p.mask_color == "#ff0066"
    assert p.logo_svg.startswith("<svg") and 'fill="#123456"' in p.logo_svg and not p.logo_url
    assert p.styles == ["body{color:red}"] and p.inline == ["padding:4px"]
    assert p.font_links == ["https://mae.example/f.woff2"]
    bw = stack.detect(html, p.scripts, p.stylesheets, p.classes, p.attrs, p.meta.get("generator", ""),
                      {"server": "Netlify"})
    names = [b["name"] for b in bw]
    assert names[0] == "WordPress" and "jQuery" in names and "Netlify" in names and "Tailwind CSS" not in names


def test_built_with_rules():
    cls = Counter({f"p-{i}": 1 for i in range(12)} | {"bg-blue-500": 1, "text-sm": 1, "md:flex": 1, "items-center": 1,
                                                       **{f"mt-{i}": 1 for i in range(12)}})
    bw = {b["name"]: b for b in stack.detect('<div id="__next"><script src="/_next/static/x.js"></script>',
                                             ["https://x.com/_next/static/x.js"], [], cls, Counter())}
    assert "Next.js" in bw and "Tailwind CSS" in bw and bw["Tailwind CSS"]["kind"] == "css"
    bw = {b["name"] for b in stack.detect("", [], ["https://cdn.jsdelivr.net/npm/bootstrap@5/dist/css/bootstrap.min.css",
                                                    "https://fonts.googleapis.com/css2?family=Material+Symbols+Outlined"],
                                          Counter(), Counter())}
    assert {"Bootstrap", "Material Icons / Symbols"} <= bw
    assert stack.detect("", [], [], Counter(), Counter()) == []
