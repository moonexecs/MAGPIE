"""
"Built with" hints for the Design Ripper: a small fixed table of well-known
fingerprints (site builders, frameworks, CSS kits, icon sets). Guesses, labelled as
such in the UI. No lookup, nothing fetched: it only reads what the scan already has.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any, Callable

# Tailwind utility classes (with optional variants like md:, hover:, dark:)
_TW = re.compile(r"^(?:[a-z0-9-]+:)*(?:(?:p|m|px|py|pt|pb|pl|pr|mx|my|mt|mb|ml|mr|gap|space-[xy])-(?:\d+(?:\.5)?|px|auto)|"
                 r"(?:bg|text|border|from|to|via|ring|fill|stroke)-(?:slate|gray|zinc|neutral|stone|red|orange|amber|"
                 r"yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)-\d{2,3}|"
                 r"text-(?:xs|sm|base|lg|\d?xl)|rounded(?:-(?:sm|md|lg|xl|2xl|3xl|full|none))?|"
                 r"(?:w|h|min-h|max-w)-(?:\d+|full|screen|auto|\w+)|items-(?:center|start|end)|"
                 r"justify-(?:between|center|start|end)|font-(?:thin|light|normal|medium|semibold|bold|extrabold|black)|"
                 r"leading-\w+|tracking-\w+|grid-cols-\d+|col-span-\d+)$")
_BS = re.compile(r"^(?:col-(?:xs|sm|md|lg|xl|xxl)-\d+|container-fluid|btn-(?:primary|secondary|outline-\w+)|"
                 r"navbar-expand(?:-\w+)?|d-(?:none|flex|block)|justify-content-\w+|mb-\d|mt-\d|row-cols-\d)$")


def _has(text: str, *needles: str) -> str:
    for n in needles:
        if n in text:
            return n
    return ""


def detect(html: str, scripts: list[str], sheets: list[str], classes: Counter, attrs: Counter,
           generator: str = "", headers: dict[str, str] | None = None, css_text: str = "") -> list[dict[str, Any]]:
    """[{name, kind, evidence}] — kind: platform | framework | css | icons | hosting."""
    low = (html or "")[:600_000].lower()
    urls = " ".join(scripts + sheets).lower()
    css = (css_text or "")[:2_000_000]
    gen = (generator or "").strip()
    h = {k.lower(): v for k, v in (headers or {}).items()}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(name: str, kind: str, evidence: str) -> None:
        if name not in seen and evidence:
            seen.add(name)
            out.append({"name": name, "kind": kind, "evidence": evidence[:120]})

    if gen:
        g = gen.lower()
        for name in ("WordPress", "Wix", "Squarespace", "Webflow", "Shopify", "Framer", "Ghost", "Hugo", "Jekyll",
                     "Gatsby", "Next.js", "Nuxt", "Astro", "Drupal", "Joomla", "Weebly", "Hexo", "Docusaurus",
                     "MkDocs", "Eleventy", "Carrd", "Duda", "HubSpot", "GoDaddy", "Jimdo", "Blogger", "Elementor",
                     "Divi", "Sphinx", "VuePress", "Typo3"):
            if name.lower() in g:
                add(name, "framework" if name in ("Next.js", "Nuxt", "Astro", "Gatsby", "Hugo", "Jekyll", "Hexo",
                                                    "Docusaurus", "MkDocs", "Eleventy", "Sphinx", "VuePress")
                    else "platform", f'<meta name="generator" content="{gen[:60]}">')
    rules: list[tuple[str, str, Callable[[], str]]] = [
        ("WordPress", "platform", lambda: _has(low, "/wp-content/", "/wp-includes/")),
        ("Squarespace", "platform", lambda: _has(low, "static1.squarespace.com", "squarespace-cdn.com",
                                                 "static.squarespace_context")),
        ("Wix", "platform", lambda: _has(low, "static.wixstatic.com", "wix-bolt", "_wixcidx", "wixbisession")),
        ("Webflow", "platform", lambda: _has(low, "data-wf-page", "website-files.com", "webflow.js")),
        ("Shopify", "platform", lambda: _has(low, "cdn.shopify.com", "shopify.theme")),
        ("Framer", "platform", lambda: _has(low, "framerusercontent.com", "data-framer", "framer.com/m/")),
        ("Ghost", "platform", lambda: _has(low, "ghost-portal", "/ghost/api/")),
        ("Drupal", "platform", lambda: _has(low, "/sites/default/files/", "drupal-settings-json")),
        ("HubSpot", "platform", lambda: _has(low, "js.hs-scripts.com", "hs-sites.com", "hubspotusercontent")),
        ("Carrd", "platform", lambda: _has(low, "carrd.co")),
        ("Notion (via Super)", "platform", lambda: _has(low, "super.so", "notion-static")),
        ("Elementor", "platform", lambda: _has(low, "elementor-", "/elementor/")),
        ("Next.js", "framework", lambda: _has(low, "/_next/", "__next_data__")),
        ("Nuxt", "framework", lambda: _has(low, "/_nuxt/", "window.__nuxt__")),
        ("Gatsby", "framework", lambda: _has(low, "___gatsby", "/page-data/")),
        ("Astro", "framework", lambda: _has(low, "astro-island", "/_astro/")),
        ("SvelteKit", "framework", lambda: _has(low, "/_app/immutable/", "data-sveltekit")),
        ("Angular", "framework", lambda: "ng-version" if attrs.get("ng-version") else ""),
        ("Vue", "framework", lambda: "data-v-* attributes" if any(k.startswith("data-v-") for k in attrs) else ""),
        ("React", "framework", lambda: _has(low, "data-reactroot", "react-dom", "__react")),
        ("jQuery", "framework", lambda: _has(urls, "jquery")),
        ("Tailwind CSS", "css", lambda: ("--tw- variables" if "--tw-" in css or "--tw-" in low else
                                        f"{n} utility classes" if (n := sum(1 for c in classes if _TW.match(c))) >= 25
                                        else "")),
        ("Bootstrap", "css", lambda: (_has(urls, "bootstrap") or ("--bs- variables" if "--bs-" in css else "") or
                                     (f"{n} Bootstrap classes" if (n := sum(1 for c in classes if _BS.match(c))) >= 6
                                      else ""))),
        ("Bulma", "css", lambda: _has(urls, "bulma")),
        ("Foundation", "css", lambda: _has(urls, "foundation.min.css", "foundation.css")),
        ("Font Awesome", "icons", lambda: (_has(urls + " " + low, "fontawesome", "font-awesome", "kit.fontawesome.com")
                                          or ("fa- classes" if any(c in classes for c in ("fa-solid", "fas", "fab",
                                                                                          "fa-brands", "far"))
                                              and any(c.startswith("fa-") for c in classes) else ""))),
        ("Material Icons / Symbols", "icons", lambda: (_has(urls, "material+icons", "material+symbols",
                                                            "material-icons", "material-symbols") or
                                                       ("material-icons classes" if any(
                                                           c.startswith(("material-icons", "material-symbols"))
                                                           for c in classes) else ""))),
        ("Bootstrap Icons", "icons", lambda: _has(urls, "bootstrap-icons") or
         ("bi- classes" if "bi" in classes and any(c.startswith("bi-") for c in classes) else "")),
        ("Lucide", "icons", lambda: _has(low, "lucide-", "data-lucide")),
        ("Ionicons", "icons", lambda: _has(urls + " " + low, "ionicons", "<ion-icon")),
        ("Feather icons", "icons", lambda: _has(low, "feather-", "data-feather")),
        ("Vercel", "hosting", lambda: "x-vercel-id header" if "x-vercel-id" in h else ""),
        ("Netlify", "hosting", lambda: "server: Netlify" if "netlify" in h.get("server", "").lower() else ""),
        ("GitHub Pages", "hosting", lambda: "server: GitHub.com" if h.get("server", "").lower() == "github.com" else ""),
        ("Cloudflare", "hosting", lambda: "cf-ray header" if "cf-ray" in h else ""),
    ]
    for name, kind, test in rules:
        try:
            ev = test()
        except Exception:                     # a hint must never break a scan
            ev = ""
        if ev:
            add(name, kind, ev)
    return out
