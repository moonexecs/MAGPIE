"""
Deep scan: let the page run like it does in a browser, then
collect what it shows. Many modern pages build their images with JavaScript,
so the Quick scan's HTML parse misses them.

How:
  - A separate process (python -m magpie.ripper.deep) opens its OWN hidden
    pywebview window (Microsoft Edge WebView2, the same engine as MAGPIE's window)
    in private mode: no cookies or storage are kept, nothing is shared with
    MAGPIE's own window, and there is NO js_api bridge (the page can't call
    Python). Downloads are refused; pop-ups and new windows are dropped (never
    opened in your browser). Sound is muted.
  - Requests from the page to this computer or the LAN (localhost, private /
    link-local addresses) are answered with 403 by the window itself.
  - It waits for the page to load, auto-scrolls step by step (until the height
    stops growing, at most MAX_SECONDS or MAX_SCREENS), then injected JS collects:
    img.currentSrc / srcset, <picture> sources, <video poster>, computed
    background images (also ::before / ::after), inline <svg> markup, and image
    entries of performance.getEntriesByType('resource').
  - The JSON comes back through evaluate_js; the window closes and its data folder
    is deleted. The server (scan.py) feeds the URLs through the same SSRF-safe
    fetcher as the Quick scan.
  - If the page is a bot check (Cloudflare "Just a moment…", CAPTCHA frames) or a
    login wall, it stops and says so. It NEVER tries to solve or bypass one.

Browse mode ("Browse it yourself", {"mode": "browse"}): the same private, bridge-less,
guarded window, but VISIBLE and in the user's hands. They scroll, open tabs, log in or get
past a check themselves; nothing is scrolled or stopped for them. Each "collect" line on
stdin collects what the page shows right now and answers {"event": "collected", ...};
"close" (or the user closing the window) ends it with {"event": "closed"}. Links that open
a new window open in the same window. Its cookies and storage vanish when it closes.

Protocol: stdin = one JSON line {"url", "max_seconds", "max_screens", "kind"?, "mode"?};
kind "design" returns DESIGN_JS's answer under "design" (and no image items);
stdout = one JSON line {"ok": true, "title", "final_url", "items": [...], "svgs": [...],
"wall": null | {...}} or {"ok": false, "error": "..."}. stderr = log lines.
The server kills the process tree on Stop or after its own time limit.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import socket
import sys
import threading
import time
from typing import Any
from urllib.parse import urlsplit

from . import fetch

log = logging.getLogger("magpie.ripper.deep")

MAX_SECONDS = 20          # auto-scrolling budget
MAX_SCREENS = 30
LOAD_TIMEOUT = 25         # waiting for the page's load event
SETTLE = 0.7              # seconds between scroll steps (lazy images start loading)

# Injected after the page loaded. Returns a JSON string (pywebview passes strings unchanged).
COLLECT_JS = r"""
(function () {
  var items = [], svgs = [], seen = {}, MAX = 6000;
  function abs(u) { try { return new URL(u, document.baseURI).href; } catch (e) { return null; } }
  function add(u, source, note, extra) {
    if (!u || typeof u !== 'string' || items.length >= MAX) return;
    u = u.trim();
    if (!u || u.indexOf('blob:') === 0) return;
    if (u.indexOf('data:') !== 0) { u = abs(u); if (!u) return; }
    else if (u.length > 3000000) return;
    var k = source + '|' + u;
    if (seen[k]) return;
    seen[k] = 1;
    var it = {url: u, source: source, note: note || ''};
    if (extra) for (var x in extra) it[x] = extra[x];
    items.push(it);
  }
  function urlsIn(css) {
    var out = [], re = /url\(\s*(?:"([^"]*)"|'([^']*)'|([^)'"]*))\s*\)/g, m;
    while ((m = re.exec(css))) out.push(m[1] || m[2] || m[3] || '');
    return out;
  }
  var imgs = document.querySelectorAll('img');
  for (var i = 0; i < imgs.length && i < 20000; i++) {
    var im = imgs[i];
    add(im.currentSrc || im.src, 'img', 'rendered', {srcset: im.getAttribute('srcset') || '',
        alt: (im.alt || '').slice(0, 300), w: im.naturalWidth || 0, h: im.naturalHeight || 0});
    if (im.src && im.src !== im.currentSrc) add(im.src, 'img', 'src');
  }
  var sources = document.querySelectorAll('picture source[srcset], source[srcset]');
  for (var s = 0; s < sources.length && s < 20000; s++) {
    var src = sources[s];
    var t = (src.getAttribute('type') || '').toLowerCase();
    if ((!t || t.indexOf('image/') === 0) && items.length < MAX)
      items.push({url: '', source: 'img', note: 'picture', srcset: src.getAttribute('srcset') || ''});
  }
  var vids = document.querySelectorAll('video[poster]');
  for (var v = 0; v < vids.length; v++) add(vids[v].poster, 'img', 'video poster');
  var all = document.querySelectorAll('*');
  for (var e = 0; e < all.length && e < 40000; e++) {
    var el = all[e];
    if (el.namespaceURI === 'http://www.w3.org/2000/svg' && el.tagName.toLowerCase() !== 'svg') continue;
    var pseudo = [null, '::before', '::after'];
    for (var p = 0; p < 3; p++) {
      var cs;
      try { cs = getComputedStyle(el, pseudo[p]); } catch (err) { continue; }
      var props = [cs.backgroundImage, cs.maskImage || cs.webkitMaskImage, cs.listStyleImage,
                   cs.borderImageSource, p ? cs.content : ''];
      for (var q = 0; q < props.length; q++) {
        var val = props[q];
        if (!val || val === 'none' || val.indexOf('url(') < 0) continue;
        var us = urlsIn(val);
        for (var r = 0; r < us.length; r++) add(us[r], 'css', p ? 'computed ' + pseudo[p] : 'computed background');
      }
    }
  }
  var svgEls = document.querySelectorAll('svg');
  for (var g = 0; g < svgEls.length && svgs.length < 300; g++) {
    var sv = svgEls[g];
    if (sv.parentElement && sv.parentElement.closest('svg')) continue;
    var html = sv.outerHTML;
    if (html && html.length < 2000000) svgs.push(html);
  }
  try {
    var res = performance.getEntriesByType('resource');
    for (var n = 0; n < res.length && n < 5000; n++) {
      var en = res[n], nm = en.name || '';
      var low = nm.split('?')[0].toLowerCase();
      if (en.initiatorType === 'img' || en.initiatorType === 'image' ||
          /\.(png|jpe?g|jfif|gif|webp|avif|svg|bmp|ico|tiff?)$/.test(low))
        add(nm, 'page', 'network');
    }
  } catch (err) {}
  var frames = [];
  var ifr = document.querySelectorAll('iframe');
  for (var f = 0; f < ifr.length && f < 50; f++) frames.push(ifr[f].src || '');
  var text = (document.body && document.body.innerText || '').slice(0, 3000);
  var pw = document.querySelectorAll('input[type=password]').length;
  return JSON.stringify({title: document.title || '', url: location.href, base: document.baseURI,
                         items: items, svgs: svgs,
                         page: {text: text, frames: frames, passwords: pw, images: imgs.length}});
})()
"""

# Design Ripper: what the running page really uses. Values are added up IN THE PAGE
# (one entry per colour / font / shadow ...), so the answer stays small whatever the page's size.
#   colours  getComputedStyle of every visible element (at most MAX_EL): background-color weighted by the
#            on-screen area it covers (its box clipped to the page, minus the boxes of descendants that
#            paint their own background), text colour by characters of text, borders / outlines / SVG
#            fill+stroke / text-decoration / gradient stops by count (gradients also by area)
#   roles    h1-h6, body text, links, buttons, nav, inputs, small print: the first visible few of each,
#            with the family that actually rendered (below), size, weight, line height, colour and the
#            background behind it (the nearest ancestor that paints one)
#   rendered family = the first family of the font-family stack that is a loaded web font
#            (document.fonts, status "loaded"), else the first one installed on this computer (a
#            canvas test: text in "X, monospace" measures differently from plain monospace, also for
#            serif and sans-serif), else the generic family. That is what the browser itself does.
#   fonts    every FontFace in document.fonts (family, weight, style, status); font files seen in
#            performance entries; @font-face / @media / :root rules of stylesheets the page may read
#   also     :root custom properties (computed values), shadows, radii, gradients, spacing,
#            max-widths, the logo / hero image / icons / theme colour as the running page has them
DESIGN_JS = r"""
(function () {
  var MAX_EL = 8000, t0 = Date.now();
  var de = document.documentElement, body = document.body || de;
  var pageW = Math.max(de.scrollWidth, body.scrollWidth || 0, window.innerWidth);
  var pageH = Math.min(Math.max(de.scrollHeight, body.scrollHeight || 0, window.innerHeight), 40 * window.innerHeight);
  var sx = window.scrollX || 0, sy = window.scrollY || 0;
  var colors = {}, shadows = {}, radii = {}, gradients = {}, spacing = {}, maxw = {}, nEl = 0;
  function C(c) {
    if (!c || c === 'transparent' || c === 'rgba(0, 0, 0, 0)' || c.indexOf('var(') >= 0) return null;
    var e = colors[c];
    if (!e) { if (Object.keys(colors).length > 600) return null; e = colors[c] = {c: c, bg: 0, text: 0, border: 0, fill: 0,
              outline: 0, decoration: 0, gradient: 0, shadow: 0, where: {}}; }
    return e;
  }
  function bump(map, k, n) { if (!k) return; if (map[k] == null && Object.keys(map).length > 300) return; map[k] = (map[k] || 0) + (n || 1); }
  function whereOf(el) {
    var t = el.tagName.toLowerCase(), out = [];
    if (t === 'button' || el.getAttribute('role') === 'button' || (t === 'input' && /submit|button/.test(el.type)) ||
        (t === 'a' && /\b(btn|button|cta)\b/i.test(el.className || ''))) out.push('buttons');
    else if (t === 'a') out.push('links');
    if (/^h[1-6]$/.test(t)) out.push('headings');
    if (t === 'input' || t === 'textarea' || t === 'select') out.push('inputs');
    if (el.closest('nav')) out.push('navigation');
    else if (el.closest('header')) out.push('header');
    else if (el.closest('footer')) out.push('footer');
    return out;
  }
  function visible(el, cs, r) {
    if (r.width < 1 || r.height < 1) return false;
    if (el.checkVisibility) { try { return el.checkVisibility({opacityProperty: true, visibilityProperty: true}); } catch (e) {} }
    return cs.visibility !== 'hidden' && cs.display !== 'none' && parseFloat(cs.opacity) > 0;
  }
  function area(r) {
    var x1 = Math.max(0, r.left + sx), y1 = Math.max(0, r.top + sy);
    var x2 = Math.min(pageW, r.right + sx), y2 = Math.min(pageH, r.bottom + sy);
    return x2 > x1 && y2 > y1 ? (x2 - x1) * (y2 - y1) : 0;
  }
  function ownText(el) {
    var n = 0;
    for (var k = el.firstChild; k; k = k.nextSibling) if (k.nodeType === 3) n += k.nodeValue.trim().length;
    return n;
  }
  function px(v) { var f = parseFloat(v); return isFinite(f) ? Math.round(f) : 0; }
  // Background areas: an element's box minus the boxes of the nearest descendants that paint their own.
  var bgOf = new Map(), bgList = [];
  var all = body.getElementsByTagName('*');
  var htmlCs = getComputedStyle(de), bodyCs = getComputedStyle(body);
  var canvas = htmlCs.backgroundColor !== 'rgba(0, 0, 0, 0)' ? htmlCs.backgroundColor
             : bodyCs.backgroundColor !== 'rgba(0, 0, 0, 0)' ? bodyCs.backgroundColor : 'rgb(255, 255, 255)';
  var root = {c: canvas, a: pageW * pageH};
  bgList.push(root);
  var bodyBg = bodyCs.backgroundColor !== 'rgba(0, 0, 0, 0)' && body !== de && bodyCs.backgroundColor !== canvas;
  if (bodyBg) { var rb = {c: bodyCs.backgroundColor, a: area(body.getBoundingClientRect())}; root.a -= rb.a; bgOf.set(body, rb); bgList.push(rb); }
  function bgParent(el) {
    for (var p = el.parentElement; p; p = p.parentElement) { var e = bgOf.get(p); if (e) return e; }
    return root;
  }
  var ROLE_SEL = {h1: 'h1', h2: 'h2', h3: 'h3', h4: 'h4', h5: 'h5', h6: 'h6', body: 'p, li, dd, td', link: 'a',
                  button: 'button, [role=button], input[type=submit], a.btn, a.button', nav: 'nav a, nav li',
                  input: 'input:not([type=hidden]):not([type=checkbox]):not([type=radio]), textarea, select',
                  small: 'small, footer p, figcaption', quote: 'blockquote', code: 'code, pre'};
  for (var i = 0; i < all.length && nEl < MAX_EL; i++) {
    var el = all[i], tag = el.tagName.toLowerCase();
    if (tag === 'script' || tag === 'style' || tag === 'noscript' || tag === 'template' || tag === 'br' ||
        tag === 'link' || tag === 'meta') continue;
    var svgChild = el.namespaceURI === 'http://www.w3.org/2000/svg';
    var cs, r;
    try { cs = getComputedStyle(el); r = el.getBoundingClientRect(); } catch (e) { continue; }
    if (!visible(el, cs, r)) continue;
    nEl++;
    var a = area(r), w = whereOf(el);
    if (svgChild) {
      if (tag !== 'svg' && tag !== 'g' && tag !== 'defs') {
        var f = C(cs.fill); if (f && cs.fill.indexOf('url(') < 0) f.fill++;
        var s = C(cs.stroke); if (s && cs.stroke !== 'none') s.fill++;
      }
      continue;
    }
    var bgc = cs.backgroundColor;
    if (bgc && bgc !== 'rgba(0, 0, 0, 0)' && el !== body) {
      var ent = {c: bgc, a: a};
      bgParent(el).a -= a;
      bgOf.set(el, ent); bgList.push(ent);
      var cb = C(bgc); if (cb) for (var q = 0; q < w.length; q++) cb.where[w[q]] = (cb.where[w[q]] || 0) + 1;
    }
    var bi = cs.backgroundImage;
    if (bi && bi.indexOf('gradient(') >= 0) {
      bump(gradients, bi.slice(0, 400));
      var stops = bi.match(/(rgba?|hsla?|oklch|oklab|lab|lch|color)\([^()]*\)/g) || [];
      for (var g = 0; g < stops.length; g++) { var cg = C(stops[g]); if (cg) { cg.gradient += 1 + a / (pageW * pageH) * 50; } }
    }
    var n = ownText(el);
    if (n) {
      var ct = C(cs.color);
      if (ct) { ct.text += n; for (var q2 = 0; q2 < w.length; q2++) ct.where[w[q2]] = (ct.where[w[q2]] || 0) + n; }
    }
    if (parseFloat(cs.borderTopWidth) > 0 || parseFloat(cs.borderBottomWidth) > 0 || parseFloat(cs.borderLeftWidth) > 0) {
      var sides = [[cs.borderTopWidth, cs.borderTopColor, cs.borderTopStyle], [cs.borderBottomWidth, cs.borderBottomColor, cs.borderBottomStyle],
                   [cs.borderLeftWidth, cs.borderLeftColor, cs.borderLeftStyle], [cs.borderRightWidth, cs.borderRightColor, cs.borderRightStyle]];
      var done = {};
      for (var sd = 0; sd < 4; sd++) if (parseFloat(sides[sd][0]) > 0 && sides[sd][2] !== 'none' && !done[sides[sd][1]]) {
        done[sides[sd][1]] = 1; var cbo = C(sides[sd][1]); if (cbo) cbo.border++;
      }
    }
    if (cs.outlineStyle !== 'none' && parseFloat(cs.outlineWidth) > 0) { var co = C(cs.outlineColor); if (co) co.outline++; }
    if (cs.textDecorationLine && cs.textDecorationLine !== 'none' && n) { var cd = C(cs.textDecorationColor); if (cd) cd.decoration++; }
    if (cs.boxShadow && cs.boxShadow !== 'none') {
      bump(shadows, cs.boxShadow.slice(0, 400));
      var sc = cs.boxShadow.match(/(rgba?|hsla?|oklch|oklab|lab|lch|color)\([^()]*\)/g) || [];
      for (var z = 0; z < sc.length; z++) { var csh = C(sc[z]); if (csh) csh.shadow++; }
    }
    var rad = cs.borderRadius;
    if (rad && rad !== '0px') bump(radii, rad);
    ['marginTop', 'marginBottom', 'paddingTop', 'paddingBottom', 'paddingLeft', 'paddingRight', 'rowGap', 'columnGap'].forEach(function (p) {
      var v = px(cs[p]); if (v > 0 && v <= 400) bump(spacing, String(v));
    });
    if (cs.maxWidth && cs.maxWidth !== 'none' && /px$/.test(cs.maxWidth)) { var mw = px(cs.maxWidth); if (mw >= 480 && mw <= 2400) bump(maxw, String(mw)); }
  }
  for (var b = 0; b < bgList.length; b++) { var eb = C(bgList[b].c); if (eb) eb.bg += Math.max(0, bgList[b].a); }
  // Fonts: which faces loaded, and which family each role really renders in.
  var loaded = {}, faces = [];
  try {
    document.fonts.forEach(function (f) {
      var fam = (f.family || '').replace(/^["']|["']$/g, '');
      if (faces.length < 300) faces.push({family: fam, weight: f.weight, style: f.style, status: f.status,
                                          range: (f.unicodeRange || '').slice(0, 80)});
      if (f.status === 'loaded') loaded[fam.toLowerCase()] = 1;
    });
  } catch (e) {}
  var GENERIC = {'serif': 1, 'sans-serif': 1, 'monospace': 1, 'cursive': 1, 'fantasy': 1, 'system-ui': 1, 'ui-serif': 1,
                 'ui-sans-serif': 1, 'ui-monospace': 1, 'ui-rounded': 1, 'emoji': 1, 'math': 1, 'fangsong': 1,
                 '-apple-system': 1, 'blinkmacsystemfont': 1};
  var ctx = document.createElement('canvas').getContext('2d'), installed = {};
  function isInstalled(fam) {
    var k = fam.toLowerCase();
    if (k in installed) return installed[k];
    var res = false, txt = 'mmmmmmmmmmlli1WQ@#';
    ['monospace', 'serif', 'sans-serif'].forEach(function (base) {
      ctx.font = '72px ' + base; var w0 = ctx.measureText(txt).width;
      ctx.font = '72px "' + fam.replace(/"/g, '') + '", ' + base; if (ctx.measureText(txt).width !== w0) res = true;
    });
    return (installed[k] = res);
  }
  function stackOf(ff) {
    return ff.split(',').map(function (s) { return s.trim().replace(/^["']|["']$/g, ''); }).filter(Boolean);
  }
  function rendered(ff) {
    var st = stackOf(ff);
    for (var k = 0; k < st.length; k++) {
      var low = st[k].toLowerCase();
      if (loaded[low]) return {family: st[k], how: 'webfont'};
      if (GENERIC[low]) return {family: st[k], how: 'generic'};
      if (isInstalled(st[k])) return {family: st[k], how: 'system'};
    }
    return {family: st[0] || '', how: 'unknown'};
  }
  function behind(el) {
    for (var p = el; p; p = p.parentElement) {
      var c = getComputedStyle(p).backgroundColor;
      if (c && c !== 'rgba(0, 0, 0, 0)' && c !== 'transparent') return c;
    }
    return canvas;
  }
  var roles = {};
  Object.keys(ROLE_SEL).forEach(function (role) {
    var els = document.querySelectorAll(ROLE_SEL[role]), best = null, seen = 0, chars = 0;
    for (var k = 0; k < els.length && seen < 40; k++) {
      var e = els[k], cs2 = getComputedStyle(e), r2 = e.getBoundingClientRect();
      if (!visible(e, cs2, r2)) continue;
      var txt = (e.innerText || e.value || e.placeholder || '').trim();
      if (!txt && role !== 'input') continue;
      seen++; chars += txt.length;
      if (!best) best = {el: e, cs: cs2, text: txt};
    }
    if (!best) return;
    // The style of the text itself: a heading often wraps its words in a <span> with its own colour or font.
    var te = best.el;
    if (role !== 'input') {
      var tw = document.createTreeWalker(best.el, NodeFilter.SHOW_TEXT), tn;
      while ((tn = tw.nextNode())) {
        var pe = tn.parentElement;
        if (!tn.nodeValue.trim() || !pe) continue;
        var cpe = getComputedStyle(pe);
        if (visible(pe, cpe, pe.getBoundingClientRect())) { te = pe; best.cs = cpe; break; }
      }
    }
    var c3 = best.cs, rf = rendered(c3.fontFamily);
    roles[role] = {stack: c3.fontFamily.slice(0, 300), family: rf.family, how: rf.how, weight: c3.fontWeight,
                   style: c3.fontStyle, size: parseFloat(c3.fontSize), line_height: c3.lineHeight,
                   letter_spacing: c3.letterSpacing, transform: c3.textTransform, color: c3.color,
                   bg: behind(te), sample: best.text.slice(0, 80), count: seen, chars: chars,
                   variation: c3.fontVariationSettings && c3.fontVariationSettings !== 'normal' ? c3.fontVariationSettings.slice(0, 80) : ''};
  });
  // Root custom properties (computed values; Chromium lists them in the computed style).
  var vars = {}, rcs = getComputedStyle(de), nv = 0;
  for (var v = 0; v < rcs.length && nv < 500; v++) {
    var name = rcs[v];
    if (name.indexOf('--') === 0) { vars[name] = rcs.getPropertyValue(name).trim().slice(0, 300); nv++; }
  }
  // Stylesheets the page may read (same origin): @font-face src, @media breakpoints.
  var sheetFaces = [], media = {};
  function walk(rules, depth) {
    if (!rules || depth > 4) return;
    for (var k = 0; k < rules.length && k < 20000; k++) {
      var ru = rules[k];
      if (ru.type === 5 && sheetFaces.length < 200) sheetFaces.push({family: ru.style.getPropertyValue('font-family').replace(/^["']|["']$/g, ''),
          src: ru.style.getPropertyValue('src').slice(0, 1500), weight: ru.style.getPropertyValue('font-weight'),
          style: ru.style.getPropertyValue('font-style'), base: ru.parentStyleSheet && ru.parentStyleSheet.href || location.href});
      else if (ru.type === 4) { bump(media, ru.conditionText || (ru.media && ru.media.mediaText) || ''); walk(ru.cssRules, depth + 1); }
      else if (ru.cssRules) walk(ru.cssRules, depth + 1);
    }
  }
  for (var sIdx = 0; sIdx < document.styleSheets.length && sIdx < 80; sIdx++) {
    try { walk(document.styleSheets[sIdx].cssRules, 0); } catch (e) {}
  }
  var fontFiles = [];
  try {
    performance.getEntriesByType('resource').forEach(function (en) {
      if (fontFiles.length < 80 && /\.(woff2?|ttf|otf)(\?|$)/i.test(en.name)) fontFiles.push(en.name);
    });
  } catch (e) {}
  // Brand: logo, hero image, icons, theme colour, share image.
  function abs(u) { try { return new URL(u, document.baseURI).href; } catch (e) { return ''; } }
  var logo = null, topLimit = Math.max(400, window.innerHeight * 0.6);
  var cands = document.querySelectorAll('header img, header svg, nav img, nav svg, a[href="/"] img, a[href="/"] svg, ' +
                                        '[class*=logo] img, [class*=logo] svg, img[class*=logo], img[alt*=logo i], ' +
                                        'svg[class*=logo], [id*=logo] img, [id*=logo] svg, img[src*=logo]');
  for (var lc = 0; lc < cands.length && !logo; lc++) {
    var le = cands[lc], lr = le.getBoundingClientRect();
    if (lr.width < 16 || lr.height < 8 || lr.top + sy > topLimit) continue;
    if (le.tagName.toLowerCase() === 'img') logo = {url: abs(le.currentSrc || le.src), alt: (le.alt || '').slice(0, 120)};
    else if (le.outerHTML.length < 300000 && !(le.parentElement && le.parentElement.closest('svg'))) logo = {svg: le.outerHTML};
  }
  var hero = null, heroA = 0, heroLimit = window.innerHeight * 1.5;
  var imgs = document.images;
  for (var h = 0; h < imgs.length && h < 3000; h++) {
    var im = imgs[h], ir = im.getBoundingClientRect();
    if (ir.top + sy > heroLimit) continue;
    var ia = ir.width * ir.height;
    if (ia > heroA && ir.width >= 300 && (im.currentSrc || im.src)) { heroA = ia; hero = abs(im.currentSrc || im.src); }
  }
  var icons = [];
  document.querySelectorAll('link[rel~=icon], link[rel~=apple-touch-icon], link[rel=mask-icon]').forEach(function (l) {
    if (icons.length < 12 && l.href) icons.push({url: l.href, rel: l.rel});
  });
  var meta = {};
  document.querySelectorAll('meta[name], meta[property]').forEach(function (m) {
    var k = (m.getAttribute('name') || m.getAttribute('property') || '').toLowerCase();
    if (/^(theme-color|og:site_name|og:image|application-name|generator|description|og:title)$/.test(k) && !(k in meta))
      meta[k] = (m.getAttribute('content') || '').slice(0, 300);
  });
  var list = Object.keys(colors).map(function (k) { return colors[k]; });
  var text = (body.innerText || '').slice(0, 3000);
  return JSON.stringify({title: document.title || '', url: location.href, base: document.baseURI,
    page: {text: text, frames: Array.prototype.map.call(document.querySelectorAll('iframe'), function (f) { return f.src || ''; }).slice(0, 50),
           passwords: document.querySelectorAll('input[type=password]').length, images: document.images.length},
    design: {page: {w: pageW, h: pageH, view: window.innerHeight}, elements: nEl, ms: Date.now() - t0,
             colors: list, roles: roles, faces: faces, vars: vars, sheet_faces: sheetFaces, media: media,
             font_files: fontFiles, shadows: shadows, radii: radii, gradients: gradients, spacing: spacing,
             max_widths: maxw, logo: logo, hero: hero, icons: icons, meta: meta, canvas: canvas,
             html_class: (de.className || '').toString().slice(0, 300)}});
})()
"""

PAGE_JS = r"""
(function () {
  var ifr = document.querySelectorAll('iframe'), frames = [];
  for (var f = 0; f < ifr.length && f < 50; f++) frames.push(ifr[f].src || '');
  return JSON.stringify({title: document.title || '', url: location.href,
    text: (document.body && document.body.innerText || '').slice(0, 3000), frames: frames,
    passwords: document.querySelectorAll('input[type=password]').length,
    images: document.querySelectorAll('img').length});
})()
"""

SCROLL_JS = r"""
(function () {
  document.querySelectorAll('video,audio').forEach(function (m) { try { m.muted = true; m.pause(); } catch (e) {} });
  var d = document.scrollingElement || document.documentElement;
  var before = d.scrollTop;
  window.scrollBy(0, Math.max(400, Math.floor(window.innerHeight * 0.9)));
  return JSON.stringify({top: d.scrollTop, moved: d.scrollTop !== before, height: d.scrollHeight,
                         view: window.innerHeight});
})()
"""


# ---------------------------------------------------------------------------
# the window side (runs only in the deep-scan process)


_host_cache: dict[str, bool] = {}


def host_is_local(host: str) -> bool:
    """True for names/addresses on this computer or the LAN (checked with the fetcher's rules)."""
    host = (host or "").strip("[]").lower()
    if not host:
        return True
    if host in _host_cache:
        return _host_cache[host]
    try:
        ip = ipaddress.ip_address(host)
        bad = not fetch.ip_allowed(ip)
    except ValueError:
        if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".lan", ".home.arpa")):
            bad = True
        else:
            bad = False
            box: list[list[str]] = []

            def look() -> None:
                try:
                    box.append([i[4][0] for i in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)])
                except OSError:
                    box.append([])
            t = threading.Thread(target=look, daemon=True)
            t.start()
            t.join(2.0)
            for a in (box[0] if box else []):
                try:
                    if not fetch.ip_allowed(ipaddress.ip_address(a.split("%")[0])):
                        bad = True
                except ValueError:
                    bad = True
    _host_cache[host] = bad
    return bad


def _patch_webview(browse: bool = False) -> None:
    """Make pywebview's Edge window safe for an untrusted page (see the module docstring)."""
    import webview
    from webview.platforms import edgechromium

    webview.settings["ALLOW_DOWNLOADS"] = False
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = False

    def no_new_windows(self, sender, args):              # pop-ups and target=_blank: dropped
        args.set_Handled(True)
        if browse:                                        # ... or, when browsing, opened right here
            try:
                uri = str(args.Uri)
                if urlsplit(uri).scheme in ("http", "https"):
                    sender.Navigate(uri)
            except Exception:
                log.exception("couldn't open the new window's link")

    original_request = edgechromium.EdgeChrome.on_web_resource_request

    def guard_requests(self, sender, args):
        try:
            uri = str(args.Request.Uri)
            parts = urlsplit(uri)
            if parts.scheme in ("http", "https", "ws", "wss") and host_is_local(parts.hostname or ""):
                env = self.webview.CoreWebView2.Environment
                deferral = args.GetDeferral()
                try:
                    args.Response = env.CreateWebResourceResponse(None, 403, "Blocked by MAGPIE", "")
                finally:
                    deferral.Complete()
                log.info("blocked %s (%s)", uri, args.ResourceContext)
                return
        except Exception:
            log.exception("request check failed")
        return original_request(self, sender, args)

    original_ready = edgechromium.EdgeChrome.on_webview_ready

    def ready(self, sender, args):
        original_ready(self, sender, args)
        try:
            sender.CoreWebView2.IsMuted = True
            sender.CoreWebView2.Settings.AreDefaultScriptDialogsEnabled = False   # alert() can't block us
        except Exception:
            pass

    edgechromium.EdgeChrome.on_new_window_request = no_new_windows
    edgechromium.EdgeChrome.on_web_resource_request = guard_requests
    edgechromium.EdgeChrome.on_webview_ready = ready


def _evaluate(window, js: str) -> dict[str, Any]:
    raw = window.evaluate_js(js)
    if isinstance(raw, str):
        return json.loads(raw)
    return raw if isinstance(raw, dict) else {}


def collect(window, max_seconds: float = MAX_SECONDS, max_screens: int = MAX_SCREENS,
            kind: str = "images") -> dict[str, Any]:
    """Wait for the page, check for a wall, scroll, collect. Runs on pywebview's worker thread.
    kind "design" (the Design Ripper) runs DESIGN_JS instead of COLLECT_JS, back at the top of the page."""
    from .parse import detect_wall
    if not window.events.loaded.wait(LOAD_TIMEOUT):
        log.info("the page didn't finish loading in %s s; collecting what is there", LOAD_TIMEOUT)
    time.sleep(0.8)
    try:
        first = _evaluate(window, PAGE_JS)
    except Exception as e:
        return {"ok": False, "error": f"The page couldn't be read ({type(e).__name__})."}
    wall = detect_wall(first.get("title", ""), first.get("text", ""), first.get("frames", []),
                       first.get("passwords", 0), first.get("images", 0))
    if wall:
        return {"ok": True, "title": first.get("title", ""), "final_url": first.get("url", ""), "items": [],
                "svgs": [], "wall": wall}
    start = time.monotonic()
    still = 0
    last_height = -1
    for _ in range(max_screens):
        if time.monotonic() - start > max_seconds:
            break
        try:
            st = _evaluate(window, SCROLL_JS)
            log.debug("scroll %s", st)
        except Exception:
            break
        time.sleep(SETTLE)
        height = int(st.get("height") or 0)
        if not st.get("moved") and height == last_height:
            still += 1
            if still >= 2:
                break
        else:
            still = 0
        last_height = height
    time.sleep(1.0)                                     # the last lazy images start loading
    if kind == "design":
        return _design(window)
    data = _evaluate(window, COLLECT_JS)
    page = data.get("page") or {}
    wall = detect_wall(data.get("title", ""), page.get("text", ""), page.get("frames", []),
                       page.get("passwords", 0), page.get("images", 0))
    return {"ok": True, "title": data.get("title", ""), "final_url": data.get("url", ""),
            "base": data.get("base") or data.get("url", ""), "items": data.get("items") or [],
            "svgs": data.get("svgs") or [], "wall": wall}


def _own_windows() -> list[int]:
    """Top-level window handles of this process (the deep-scan form)."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    pid = ctypes.windll.kernel32.GetCurrentProcessId()
    found: list[int] = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _l):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid:
            buf = ctypes.create_unicode_buffer(64)
            user32.GetWindowTextW(hwnd, buf, 64)
            if buf.value == WINDOW_TITLE:
                found.append(hwnd)
        return True
    user32.EnumWindows(proc(cb), 0)
    return found


def _show_invisibly() -> None:
    """
    A window that is never shown never renders, so lazy images (IntersectionObserver,
    loading="lazy") would never load. So the form is "shown" fully transparent
    (layered, alpha 0: mouse clicks go straight through it), as a tool window (no
    taskbar button, not in Alt+Tab) and without taking the focus. Nothing is visible.
    """
    if sys.platform != "win32":
        return
    import ctypes
    user32 = ctypes.windll.user32
    user32.GetWindowLongW.restype = ctypes.c_long
    GWL_EXSTYLE, WS_EX_LAYERED, WS_EX_TOOLWINDOW, WS_EX_APPWINDOW = -20, 0x80000, 0x80, 0x40000
    WS_EX_NOACTIVATE, WS_EX_TRANSPARENT, LWA_ALPHA, SW_SHOWNOACTIVATE = 0x8000000, 0x20, 0x2, 4
    for _ in range(50):
        hwnds = _own_windows()
        if hwnds:
            break
        time.sleep(0.1)
    for hwnd in hwnds:
        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        ex = (ex | WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT) & ~WS_EX_APPWINDOW
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex)
        user32.SetLayeredWindowAttributes(hwnd, 0, 0, LWA_ALPHA)
        user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)


WINDOW_TITLE = "MAGPIE deep scan"
BROWSE_TITLE = "MAGPIE: browse {site}, then press \u201cCollect images\u201d in MAGPIE"
BROWSE_MAX_SECONDS = 30 * 60      # the server closes the window after this
BROWSE_INVISIBLE = False          # tests only (set by the test's child command): no window on screen


def _design(window, top: bool = True) -> dict[str, Any]:
    """DESIGN_JS's answer (a fixed header is measured where it sits at the top of the page)."""
    from .parse import detect_wall
    if top:
        try:
            window.evaluate_js("window.scrollTo(0, 0); 1")
        except Exception:
            pass
        time.sleep(0.6)
    data = _evaluate(window, DESIGN_JS)
    page = data.get("page") or {}
    wall = detect_wall(data.get("title", ""), page.get("text", ""), page.get("frames", []),
                       page.get("passwords", 0), page.get("images", 0)) if top else None
    return {"ok": True, "title": data.get("title", ""), "final_url": data.get("url", ""),
            "base": data.get("base") or data.get("url", ""), "items": [], "svgs": [],
            "design": data.get("design") or {}, "wall": wall}


def collect_now(window, kind: str = "images") -> dict[str, Any]:
    """Browse mode: what the page shows right now (no waiting, no scrolling, no wall check)."""
    if kind == "design":
        return _design(window, top=False)
    data = _evaluate(window, COLLECT_JS)
    return {"ok": True, "title": data.get("title", ""), "final_url": data.get("url", ""),
            "base": data.get("base") or data.get("url", ""), "items": data.get("items") or [],
            "svgs": data.get("svgs") or [], "wall": None}


def browse(url: str, send, kind: str = "images") -> int:
    """The visible "Browse it yourself" window; commands come on stdin (collect | close)."""
    import webview
    _patch_webview(browse=True)
    site = (urlsplit(url).hostname or "the page").removeprefix("www.")
    title = WINDOW_TITLE if BROWSE_INVISIBLE else BROWSE_TITLE.format(site=site)
    if kind == "design" and not BROWSE_INVISIBLE:
        title = title.replace("Collect images", "Collect design")
    window = webview.create_window(title, url, width=1280, height=900, hidden=BROWSE_INVISIBLE,
                                   focus=not BROWSE_INVISIBLE)

    def commands() -> None:
        for line in sys.stdin:
            cmd = line.strip()
            if cmd == "collect":
                try:
                    send({"event": "collected", **collect_now(window, kind)})
                except Exception as e:
                    log.exception("collect failed")
                    send({"event": "collected", "ok": False,
                          "error": f"The page couldn't be read ({type(e).__name__})."})
            elif cmd == "close":
                break
        try:
            window.destroy()
        except Exception:
            pass

    def run() -> None:
        if BROWSE_INVISIBLE:
            _show_invisibly()
        window.events.loaded.wait(LOAD_TIMEOUT)
        send({"event": "ready"})
        threading.Thread(target=commands, daemon=True).start()

    webview.start(run, gui="edgechromium", private_mode=True, debug=False)
    send({"event": "closed"})
    return 0


def main() -> int:
    """The deep-scan process: one page, one hidden window, one JSON line out."""
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    out = sys.stdout

    def send(obj: dict[str, Any]) -> None:
        out.write(json.dumps(obj, ensure_ascii=True) + "\n")
        out.flush()

    try:
        job = json.loads(sys.stdin.readline() or "{}")
        url = str(job.get("url") or "")
        fetch.check_url(url)
    except fetch.BlockedURL as e:
        send({"ok": False, "error": e.message})
        return 1
    except ValueError:
        send({"ok": False, "error": "Bad deep-scan request."})
        return 2
    max_seconds = float(job.get("max_seconds") or MAX_SECONDS)
    max_screens = int(job.get("max_screens") or MAX_SCREENS)
    kind = "design" if job.get("kind") == "design" else "images"
    if job.get("mode") == "browse":
        try:
            return browse(url, send, kind)
        except Exception as e:                             # pragma: no cover - needs WebView2
            log.exception("browse window failed")
            send({"event": "closed", "error": f"The browser window couldn't start ({type(e).__name__})."})
            return 1
    try:
        import webview
        _patch_webview()
    except Exception as e:                                 # pragma: no cover - needs WebView2
        send({"ok": False, "error": f"The hidden browser window couldn't start ({type(e).__name__})."})
        return 1
    result: dict[str, Any] = {"ok": False, "error": "The hidden browser window closed early."}
    # No js_api: the page gets no bridge to Python. hidden=True: never shown, no taskbar button.
    window = webview.create_window(WINDOW_TITLE, url, hidden=True, width=1280, height=900, focus=False)

    def run() -> None:
        try:
            _show_invisibly()
            result.clear()
            result.update(collect(window, max_seconds, max_screens, kind))
        except Exception as e:
            log.exception("deep scan failed")
            result.clear()
            result.update({"ok": False, "error": f"The deep scan failed ({type(e).__name__})."})
        finally:
            try:
                window.destroy()
            except Exception:
                pass

    webview.start(run, gui="edgechromium", private_mode=True, debug=False)
    send(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
