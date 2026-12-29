"""
The Image Ripper: find every image on a web page, show them,
save the ones the user ticks.

  parse.py     HTML / CSS / srcset / JSON-LD / manifest extraction (pure)
  fullsize.py  "full size" rules: unwrap image proxies, strip CDN resize params (pure)
  sniff.py     what a file really is (magic bytes) and its pixel size (pure)
  fetch.py     the SSRF-safe fetcher: public http(s) only, connects to the vetted IP
  deep.py      Deep scan: the page runs in a hidden, private WebView2 window (own process)
  scan.py      one scan as a background task: page -> candidates -> cached images

This is the only part of MAGPIE that contacts arbitrary sites: the page the user
pasted and what that page references. Never anything else, never telemetry.
"""
