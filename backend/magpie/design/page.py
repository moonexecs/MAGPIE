"""
What a page's HTML itself says about its design (Design Ripper, Quick scan): the
<style> blocks and style="" attributes (handed to css.py), meta tags (theme-color,
generator, site name, share image), icons, stylesheet / font-service links, scripts and
class names (for the "built with" hints), and a first guess at the logo.

Pure: nothing here touches the network.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from html.parser import HTMLParser

from ..ripper.parse import absolute

MAX_CLASSES = 20000
MAX_INLINE_STYLE = 400_000        # characters of style="" text kept
_LOGO = re.compile(r"logo|brand|site-?title|wordmark", re.I)


@dataclass
class PageFacts:
    url: str
    title: str = ""
    styles: list[str] = field(default_factory=list)             # <style> block texts
    inline: list[str] = field(default_factory=list)             # style="" values
    meta: dict[str, str] = field(default_factory=dict)          # lower-case name/property -> content
    theme_colors: list[str] = field(default_factory=list)
    icons: list[tuple[str, str]] = field(default_factory=list)  # (url, rel)
    mask_color: str = ""
    stylesheets: list[str] = field(default_factory=list)
    font_links: list[str] = field(default_factory=list)         # preload as=font, font-service links
    scripts: list[str] = field(default_factory=list)
    classes: Counter = field(default_factory=Counter)
    attrs: Counter = field(default_factory=Counter)             # notable attribute names (data-wf-page, ng-version...)
    logo_url: str = ""
    logo_svg: str = ""
    og_image: str = ""
    lang: str = ""

    @property
    def site_name(self) -> str:
        for k in ("og:site_name", "application-name", "apple-mobile-web-app-title"):
            if self.meta.get(k):
                return self.meta[k][:120]
        return ""


class _Reader(HTMLParser):
    def __init__(self, raw: str, url: str):
        super().__init__(convert_charrefs=True)
        self.raw = raw
        self.f = PageFacts(url=url)
        self.base = url
        self.stack: list[tuple[str, bool]] = []      # (tag, logo-ish?)
        self.in_title = self.in_style = False
        self.parts: list[str] = []
        self.svg_logo_start: int | None = None
        self.svg_depth = 0
        self.lines = [0] + [m.end() for m in re.finditer("\n", raw)]
        self.inline_len = 0

    def _offset(self) -> int:
        line, col = self.getpos()
        return (self.lines[line - 1] if line - 1 < len(self.lines) else len(self.raw)) + col

    def _logo_context(self) -> bool:
        return any(lg for _t, lg in self.stack[-6:])

    def handle_starttag(self, tag: str, attrs_list) -> None:
        a = {k: (v or "") for k, v in attrs_list}
        for k in a:
            if k.startswith(("data-wf-", "data-framer", "ng-version", "data-reactroot", "data-v-", "data-astro",
                             "data-svelte", "data-turbo", "data-sveltekit", "data-n-head", "data-gatsby")):
                self.f.attrs["data-v-" if k.startswith("data-v-") else k] += 1
        if "class" in a and sum(self.f.classes.values()) < MAX_CLASSES:
            for c in a["class"].split():
                self.f.classes[c] += 1
        if a.get("style") and self.inline_len < MAX_INLINE_STYLE:
            self.f.inline.append(a["style"])
            self.inline_len += len(a["style"])
        logoish = bool(_LOGO.search(" ".join((a.get("class", ""), a.get("id", ""), a.get("alt", ""),
                                               a.get("aria-label", ""), a.get("title", "")))))
        if tag == "a" and (a.get("href") in ("/", "./", self.f.url) or a.get("rel") == "home"):
            logoish = True
        if self.svg_depth:
            if tag == "svg":
                self.svg_depth += 1
            return
        if tag == "html":
            self.f.lang = a.get("lang", "")[:20]
        elif tag == "base" and a.get("href"):
            b = absolute(self.f.url, a["href"])
            if b:
                self.base = b
        elif tag == "title":
            self.in_title, self.parts = True, []
        elif tag == "style":
            self.in_style, self.parts = True, []
        elif tag == "meta":
            name = (a.get("name") or a.get("property") or a.get("itemprop") or "").lower().strip()
            content = a.get("content", "").strip()
            if name and content:
                if name == "theme-color":
                    self.f.theme_colors.append(content[:60])
                self.f.meta.setdefault(name, content[:500])
                if name in ("og:image", "og:image:url", "og:image:secure_url", "twitter:image") and not self.f.og_image:
                    self.f.og_image = absolute(self.base, content) or ""
        elif tag == "link":
            rels = set(a.get("rel", "").lower().split())
            href = absolute(self.base, a.get("href"))
            if not href:
                pass
            elif rels & {"icon", "shortcut", "apple-touch-icon", "apple-touch-icon-precomposed", "mask-icon"}:
                self.f.icons.append((href, " ".join(sorted(rels))))
                if "mask-icon" in rels and a.get("color"):
                    self.f.mask_color = a["color"][:40]
            elif "stylesheet" in rels:
                self.f.stylesheets.append(href)
            elif "preload" in rels and a.get("as", "").lower() == "font":
                self.f.font_links.append(href)
        elif tag == "script" and a.get("src"):
            u = absolute(self.base, a["src"])
            if u:
                self.f.scripts.append(u)
        elif tag == "img" and not self.f.logo_url and (logoish or self._logo_context()):
            src = a.get("src") or a.get("data-src") or ""
            u = absolute(self.base, src) if src and not src.startswith("data:") else None
            if u:
                self.f.logo_url = u
        elif tag == "svg":
            self.svg_depth = 1
            if not self.f.logo_svg and not self.f.logo_url and (logoish or self._logo_context()):
                self.svg_logo_start = self._offset()
        if tag not in ("img", "meta", "link", "br", "hr", "input", "source", "svg"):
            self.stack.append((tag, logoish))

    def handle_endtag(self, tag: str) -> None:
        if self.svg_depth:
            if tag == "svg":
                self.svg_depth -= 1
                if not self.svg_depth and self.svg_logo_start is not None:
                    end = self.raw.find(">", self._offset())
                    text = self.raw[self.svg_logo_start:end + 1 if end >= 0 else len(self.raw)]
                    if len(text) < 300_000 and re.search(r"<(path|rect|circle|polygon|text|g)\b", text, re.I):
                        self.f.logo_svg = text
                    self.svg_logo_start = None
            return
        if tag == "title" and self.in_title:
            self.in_title = False
            self.f.title = re.sub(r"\s+", " ", "".join(self.parts)).strip()[:300]
        elif tag == "style" and self.in_style:
            self.in_style = False
            self.f.styles.append("".join(self.parts))
        for i in range(len(self.stack) - 1, max(-1, len(self.stack) - 12), -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data: str) -> None:
        if self.in_title or self.in_style:
            self.parts.append(data)


def read_page(html_text: str, url: str) -> PageFacts:
    r = _Reader(html_text, url)
    try:
        r.feed(html_text)
        r.close()
    except Exception:                       # HTMLParser is forgiving; never let a page crash a scan
        pass
    return r.f


def inline_css(facts: PageFacts) -> str:
    """style="" values as one stylesheet, so css.analyze can read them like any rule."""
    return "\n".join(f"[style]{{{s}}}" for s in facts.inline)
