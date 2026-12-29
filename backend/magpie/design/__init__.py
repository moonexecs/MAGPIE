"""
The Design Ripper: colours, fonts and the rest of a web
page's visual system. Pure functions where possible; scanning reuses the Image
Ripper's ScanManager (ripper/scan.py, scans of kind "design").

  color.py     every CSS colour syntax, sRGB <-> CIELAB, ΔE2000, merging, roles, WCAG contrast
  css.py       colours, @font-face, tokens, @media, shadows, gradients, radii, spacing from CSS text
  page.py      what the HTML itself says (meta, icons, font links, scripts, inline styles)
  fontfile.py  the name / OS/2 tables of TTF, OTF, WOFF and WOFF2 files
  fonts.py     weight names, where a font comes from, official links, role resolution
  stack.py     "built with" hints (a fixed rule table, no lookup)
  report.py    quick + deep + font files + image colours -> the report the tab shows
  export.py    ASE, GPL, CSS, JSON and plain-text writers
  google_fonts.json   Google's family list, made at build time by scripts/update_google_fonts.py
"""
