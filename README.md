# MAGPIE

A local, open-source media downloader and **pre-download trimmer** for video editors.
Paste a YouTube / Twitch / TikTok / X / Instagram / SoundCloud link, set in and out points, and download
**only that section** as a file that drops straight into DaVinci Resolve (free).

Everything runs on your own computer. There is no telemetry, no analytics and no ads.
The only network traffic goes to the media sites themselves (and, in the Website Ripper,
the page you paste and what it uses), plus the update checks
(PyPI for the download engine, GitHub for MAGPIE itself; once a day at most, and you can turn them off).

> Status: **1.1.0**, all phases done, installer included: MAGPIE opens on a **Home** screen and has tool
> tabs (**Downloader · Converter · Trimmer · Website Ripper · Touch Up**); all five work.
> The **Website Ripper** has two sides, **Images** and **Design** (the switch above its link bar). **About** (top
> right) shows the version, what's new, privacy notes, your data folder and every open-source
> part with its licence (also in `THIRD-PARTY-NOTICES.txt`). The first start shows a short
> welcome on Home; About › *Show the welcome again* brings it back.

### Home
MAGPIE starts on **Home** (Settings › Window › *Start on* can open the last tool instead).
Paste a link or a file's path into the big box, or drop files on it: a YouTube, Twitch,
TikTok, X, Instagram or SoundCloud link opens in the Downloader; another web page offers **Get its
images** or **Get its design** (the Website Ripper's two sides; the Downloader itself takes
only those six sites); videos ask **Trim** or
**Convert**; pictures and audio open in the Converter. Below are the five tools, your last six jobs (Open, Show in folder, *Again*) and the engine's
version. Click the **MAGPIE** logo, or press **Esc** in a tool, to come back.

## Install (Windows 11, 64-bit)
Get one of these from the [latest release](https://github.com/moonexecs/MAGPIE/releases/latest). Both contain
everything MAGPIE needs, and they are the same program:

- **`MAGPIE-Setup.exe`**, the installer: adds MAGPIE to the Start menu and lets you pick the folder. It needs no
  administrator rights. To update, run the new one over the old one; your settings and history stay.
- **`MAGPIE-Portable.zip`**, no installation: unpack the whole zip, then start `MAGPIE.exe` in its folder. Settings and
  history stay in its `data` folder; delete the MAGPIE folder and it's gone (your downloads stay where you saved them).
  To update, unpack the new version and move `data` into it.

**Windows will probably warn you** ("Windows protected your PC"), because MAGPIE isn't signed with a paid certificate.
Choose **More info**, then **Run anyway**. If you'd rather check first: the code is all here, and `SHA256SUMS.txt` in the
release has each file's checksum. Compare it with the result of `Get-FileHash .\MAGPIE-Setup.exe` in PowerShell.

## Setup from the source code (Windows 11)

1. Open PowerShell in the `MAGPIE` folder.
2. Run:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\setup.ps1
   ```
   The script checks what you have and names anything missing in one line. It asks before
   installing each missing tool, and installs only via `winget` from the official source.
   It then creates `.venv`, installs the Python packages from hash-pinned lock files, and
   builds the window UI with `npm ci --ignore-scripts`.
3. Optional: put a **MAGPIE** shortcut on your desktop:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\scripts\make-shortcut.ps1
   ```
4. Start MAGPIE: double-click **`MAGPIE.bat`** (or the shortcut). It opens the MAGPIE window with no console. Starting it again while it is open brings the open
   window to the front instead of starting a second copy.

## Making the installer (to give MAGPIE to someone)
Everything ends up in `release\` (not in git): **`MAGPIE-Setup.exe`**, **`MAGPIE-Portable.zip`** and `SHA256SUMS.txt`;
`release\MAGPIE\` is the same program unpacked. Once, for the build environment:
```powershell
py -3.12 -m venv .venv-build
.venv-build\Scripts\python.exe -m pip install --require-hashes -r requirements-build.txt
.venv-build\Scripts\python.exe -m pip install --require-hashes --no-build-isolation -r requirements.txt
.venv-build\Scripts\python.exe -m pip install --require-hashes -r requirements-package.txt
.venv-build\Scripts\python.exe -m pip uninstall -y mutagen
winget install --id JRSoftware.InnoSetup --exact --source winget
```
Then, each time:
```powershell
.venv-build\Scripts\python.exe installer\build.py
```
It contains Python, FFmpeg and Deno, so the other PC needs nothing else. It contains **no** settings, history, logs or
source files: the build reads every file of the result and stops if your user name, your e-mail or this folder's path is
in it. MAGPIE isn't code-signed, so Windows may show "Windows protected your PC": **More info › Run anyway**.

## Using it

### One video
1. Paste a YouTube / Twitch / TikTok / X / Instagram / SoundCloud link in the box at the top (or drop it
   there) and press **Load**.
2. Preview it and mark the section you want: drag the handles on the timeline, or use the
   keys. **I** / **O** set in and out, **Space** plays, **J** / **K** / **L** shuttle,
   **←** / **→** step (with **Shift**: one frame), **[** / **]** jump to in / out.
   **+ Add a part** gives you more than one section of the same video.
3. Pick what to **export as**:
   - **Video**: an MP4 any player opens.
   - **Discord ready**: an MP4 under a size you pick.
   - **Custom export… › Edit in Resolve**: a file DaVinci Resolve (free) opens on Windows, with a constant
     frame rate and PCM audio (H.264 + PCM `.mov`, or DNxHR).
   - **Audio only**: WAV, MP3 or M4A.
4. Type a name if you want one, choose the folder and press **Download** (the finer controls are under **Advanced options**). Only the marked section is downloaded and cut.

### Playlists and many links
Paste a playlist or channel link, or several links (one per line), and MAGPIE opens them
as a list. Tick what you want, set one purpose for all, press **Download N items**. Items
you downloaded before are skipped when **Skip already downloaded** is on.
**← Main screen** (or **Esc**) takes you back to the main screen at any time. A running
list keeps running: the Downloads panel at the bottom keeps showing it, and
**Return to the list** brings it back.

### Dropping things in
Files dropped on the window open in the tool on screen; dropped on a **tool's name at the top**, they open in that tool.
Pictures dragged from a web page (Google Images, Discord…) work too.

### Converter (files on this computer)
Open the **Converter** tab and add files: drop them from Explorer onto the window, use
**Browse…**, or paste a file or folder path (a folder adds the media files directly inside
it). Pick a format per kind of file (**Videos → MP4**, **Images → PNG**, **Audio → MP3**…);
click a file to give it its own format or settings, or to see exactly what will happen.

- **Pictures** (PNG, JPG, WebP, AVIF, GIF, BMP, TIFF; HEIC and SVG in): quality, size
  (fit in a box or a percentage, never enlarged), keep transparency or fill it with a
  colour. Animated GIF/WebP stay animated as GIF/WebP. iPhone HEIC photos work. SVGs are
  drawn by the window at the width you choose (FFmpeg can't read SVG).
- **Videos** (MP4, MKV, WebM, MOV, the three Resolve formats): when the codecs already fit
  the new container the file is **remuxed** (instant, no quality loss); each file says
  which it gets and why ("Re-encode (needed because VP9 video can't go in .mp4)").
  Subtitles and chapters come along where the format allows.
- **Audio** (MP3, WAV, FLAC, M4A, OGG, Opus), also **extract the sound** of a video. Tags
  and cover art are kept where the format allows.
- **Video → GIF**: shorten it, change the speed (0.5× to 4×), crop it, 10 to 30 fps, any width;
  you get a warning when it will be big.

New files go **next to the originals** (or a folder you pick). Nothing is ever replaced: a
taken name becomes `clip (2).mp4`. Pictures convert 4 at a time; videos follow **N at a
time**. In a browser (not the MAGPIE window) dropping can't give MAGPIE the file's path:
use Browse… or paste the path.

### Trimmer (your own clips)
Open the **Trimmer** tab and add a video (a game clip from OBS, ShadowPlay or CS) the same
ways: drop it on the window, **Browse…**, or paste its path. The first one opens at once;
several make a **strip of clips** along the top (thumbnail, length, "trimmed ✓") and
**N** / **P** step through them. Mark the part you want with the Downloader's keys
(**I** / **O**, Space, J/K/L, ←/→ and Shift for one frame, [ / ], M) or by typing the
times; add segments for several parts.

Videos the window can't play (HEVC, ProRes, 10-bit, HDR…) get a 540p preview copy made on
the side ("Preparing preview… 40 %"); you can type in/out meanwhile, and the export always
uses the original.

Presets:
- **Fit under a size** (10 / 25 / 50 MB or your own): two-pass H.264 that lands under the
  limit (1 MB = 1,000,000 bytes, as Discord counts). It lowers the resolution (and if it
  must, the frame rate) so it still looks clean, checks the size afterwards and tries once
  more at 90 % if needed. A clip too long for the size is refused up front with the longest
  length that fits.
- **1080p fast / 720p fast**: NVENC when the GPU has it (x264 otherwise); never upscales.
- **High quality**: x264 CRF 17 (or **Faster (GPU)** with NVENC).
- **Original (no re-encode)**: an instant copy. It can only start on a keyframe, so the
  panel tells you where the cut really starts ("0.10 s earlier than marked").
- **More formats**: the Downloader's (Video MP4, Resolve formats, sound only).

Game-clip details: several audio tracks (game + mic) are mixed into one for Fit and Fast and
kept separate otherwise, or pick one track by its name. HDR is tone-mapped to normal
colours. Variable frame rate is kept (the Resolve formats make it constant). Several
segments become separate files or one joined file.

**Ctrl+Enter** exports the clip on screen; **Export all** does the strip with one preset
(or give a clip **its own preset**); clips with nothing marked are listed before they are
exported whole. New files go next to the original as `{name} (trim {in}-{out}).{ext}`
(change it in Settings), never over an existing file. A finished clip has **Copy file**
(paste it straight into Discord or Explorer), **Show in folder** and **Open**.

### Website Ripper › Images (the images of a web page)
Paste a page link and press **Scan** (or just paste: it starts by itself). MAGPIE reads the
page and its stylesheets and shows every image it uses in a grid on a checkerboard (so
transparency shows): `<img>`, `srcset` and `<picture>` (the largest one), lazy images
(`data-src`…), CSS backgrounds, inline SVGs (each icon of an SVG sprite separately), `data:`
images, `og:image` / Twitter cards / JSON-LD logos, favicons and the web manifest's icons,
and links that point straight at an image. Each card shows the size in pixels, the file size,
the type and where it was found. When the page shows a resized copy (WordPress `-300x200`,
Shopify `_400x`, Next.js `/_next/image`, Cloudinary, Wikimedia thumbs…), MAGPIE tries the
original first and marks it **full**.

**Deep scan** runs the page like a browser, in a hidden private window: it scrolls to the end
so lazy images load, then collects what the page built with JavaScript. Use it when a quick
scan finds few images (MAGPIE suggests it then), or when the quick scan meets a bot check:
being a real browser, Deep scan often gets through checks that need nothing from you. If the site still shows a bot check (CAPTCHA, "Just a moment…") or a login
page, the scan stops and says so: MAGPIE never solves or gets around these.

**Browse it yourself** opens the page in a visible private MAGPIE window that you drive:
scroll, open tabs, log in or pass a check yourself, then press **Collect images** in MAGPIE.
Collect as often as you like; **Close window** ends it and keeps what was collected. Nothing
of the window (cookies, logins) is kept after it closes, and it closes by itself after 30
minutes.

Filter by type, **Hide tiny** (under 32 px, on by default: tracking pixels), a minimum width,
where it was found, or text; sort by page order, file size or dimensions. Click to tick,
Shift-click for a range, **All ≥ 500 px**; **Edit** opens an image in Touch Up; double-click (or Enter) opens the big view with
**Copy image** and **Copy URL** (← → move, Space ticks, Esc closes). **Save as** Original, PNG
or JPG (SVGs are drawn at their own width, at least 1024 px), into
`<download folder>\Images\<site>\` or a folder you pick. Images are copied from the scan
(nothing is downloaded twice), names come from the image links, and an existing file is never
replaced. History lists each save with **Scan again**. Limits (largest image, images per scan,
all images together) are in Settings.

Only save images you have the right to use.

### Website Ripper › Design (the colours, fonts and styles of a web page)
Paste a page link and press **Scan**. MAGPIE reads the page, its stylesheets and the names
inside its font files, and shows cards: **Palette** (swatches with hex, RGB and HSL, a role
guess such as background, text or accent, and the site's CSS variable names; click a swatch
to copy its hex), **Fonts** by role ("Headings: Playfair Display, Bold (700), 48 px / 1.1")
with a link to the font's **official** page when there is one (Google Fonts, Adobe Fonts,
Fontshare), **Type scale**, **Contrast** (WCAG AA/AAA), **Tokens** (`--custom-properties`),
**Effects** (gradients, shadows, corner radius, with live previews), **Layout** (spacing,
content width, breakpoints), **Brand** (logo, icons, theme colour, share image; **Get all
images** opens the Image Ripper) and **Built with** (guesses such as WordPress or Tailwind).

**Deep scan** is the accurate one: it runs the page in a hidden private window and measures
how much of the screen each colour covers and which font the page really draws. **Browse it
yourself** works as in the Image Ripper (**Collect design**). Sites often rename fonts
(`font_0`); MAGPIE reads the font file's own name table to say what it really is.

**Export** writes `palette.ase` (Photoshop, Illustrator, InDesign), `palette.gpl` (GIMP,
Krita, Inkscape), `palette.css`, `design.json`, `palette.png` (a swatch sheet) and/or
`summary.txt` into `<download folder>\Design\<site>\` or a folder you pick; **Copy all as
text** puts the whole report on the clipboard. History lists each export with **Scan again**.

Fonts are often licensed: use the official links to get them. MAGPIE reads a site's font
files only for their names (and, if you tick *Preview with the site's fonts*, to draw the
samples); it never saves them. The list of Google Fonts names ships with MAGPIE
(`design/google_fonts.json`, made by `scripts/update_google_fonts.py`), so no font service is
asked anything while you use it.

### Touch Up (small image fixes)
Open a picture with **Browse…**, by dropping it, by pasting it (Ctrl+V) or by typing its path.

- **Left:** the tools, as icons: Hand (H), Move (V), Remove background (G), Magic wand (W), Brush (B), Eraser (E),
  Restore brush (R), Pen (P), the lassos (L, press again for the next one; M for Magnetic), Crop (C) and
  Pick a colour (I). Hold the pointer over one to see its name.
- **Brush** paints with the current colour: size, hardness and opacity (one stroke never gets darker where it
  crosses itself). Alt+click takes a colour from the picture, X swaps the two colours. **Eraser** makes parts
  transparent. **Restore brush** brings the picture back where it was erased or its background removed, and
  takes off paint. All three stay inside a selection; `[` and `]` change their size.
- **Top:** the **Image** menu (open or add a picture, resize, crop, trim, rotate, flip, canvas), **Adjust** (fill, replace a colour,
  hue / brightness / contrast, invert, greyscale) and **Effects** (outline, drop shadow), Undo / Redo, and
  hold-to-see-the-original. The row below has the current tool's options.
- **Right:** the **Colour** panel (for the Brush and Pick a colour), and only what the current tool or menu item needs.
- **Layers** (bottom right): drop or paste a picture while one is open to put it on top, or use the picture button.
  Click a layer to work on it, double-click its name to rename it, drag it (or Alt+↑ / ↓) to reorder; the eye hides it.
  **Move** (V) drags a layer, resizes it at its corners, around its middle (Shift: freely) and turns it at the round handle (Shift: steps
  of 15°); arrow keys nudge it by 1 pixel, with Shift by 10. The **Image** menu changes the whole picture, everything
  else the picked layer. All layers together can hold 100 megapixels. Layers aren't saved: the export is one flat picture.
- **Save & Export** (top right, or Ctrl+S): PNG, WebP or JPG, size, folder, Copy image, Copy file. An existing
  file is never replaced.

Everything runs on your computer, without AI: photos with busy backgrounds are cut out by hand.

### Jobs panel (the queue)
The panel at the bottom shows every job of every tool: downloads with their stage (getting
info, downloading, converting…), progress, speed and time left, and conversions with their
target and how they're done. **N at a time** sets how many downloads and video conversions
run together. Failed jobs have **Retry**. When a download failure looks like a site change,
the error offers **Update engine**.

### History
**History** (top right) keeps every finished or failed download, conversion and trimmed
clip, and every
list with the reason each failed item failed. You can:
- search titles, links, file names and error messages, and show one tool's jobs;
- **Convert again…**: put a converted file's original back in the Converter with the same
  settings;
- open a file, show it in its folder, or copy its path or link;
- **Trim again…**: re-open the video in the trimmer with the same section, to grab a
  different one (a Trimmer clip re-opens its original in the Trimmer with the same
  segments and preset; **Copy file** puts the clip itself on the clipboard);
- **Edit again…**: a Touch Up picture's original opens again (for a pasted one, **Edit saved picture…**);
- for a list: open the failed links as a new list, or copy them.

History lives in `%LOCALAPPDATA%\MAGPIE\history.db` (SQLite). **Clear history…** empties it; your files
are never touched.

### Settings
- **Folders and file names**: the default folder, "ask every time", a folder per platform,
  the subfolder and file name templates (with a live sample), and cover art.
- **Downloads and batches**: how many at a time, the pause between list items, which way to
  YouTube is tried first, playlist folder / numbering / order, and the download archive (**View** / **Clear…**
  for `archive.txt` in the data folder).
- **Logins (cookies)**, per platform: see below.
- **Window**: watch the clipboard (off by default; when on, copying a supported link shows
  a small "Load it" banner and nothing else).
- **Download engine**: stable or nightly channel, and the daily check.

The window remembers its size, position and whether it was maximized.

### Logins (cookies)
Some Instagram and X posts, age-restricted videos and private videos need you to be signed
in. Per platform you can choose:
- **None** (default).
- **Use cookies from Firefox**: yt-dlp reads them from your Firefox profile when a download
  runs. Firefox must have been used to sign in to that site.
- **Use a cookies.txt file**: a Netscape-format `cookies.txt` you already have.

On Windows, yt-dlp generally **can't read Chrome's (or Edge's) cookies** because of their
newer encryption, so Chrome isn't offered. Firefox works. Use a **secondary account** if you
can: automated downloading on your main account can get it flagged.
MAGPIE stores only your choice and the file's path. It never reads, copies, uploads or
logs the cookies themselves.

### Update engine
Sites change often, and a new yt-dlp is usually the fix when downloads start failing.
**Engine** (top right) shows the installed version and the newest one on PyPI. **Update
engine** installs it into MAGPIE's own `.venv` and shows *old → new*. Nothing else on
your computer changes.
- **MAGPIE itself:** once a day at most, at startup, it asks GitHub for the latest release and shows a banner with a button to the
  download page. It never downloads or installs itself. Run the new `MAGPIE-Setup.exe` over the old one: settings and history stay.
- MAGPIE checks PyPI at most **once a day** at startup and shows a banner if there is
  an update. It never installs anything until you press the button.
- The **nightly** channel gets fixes sooner. Switch back to **stable** at any time; the
  next update installs the newest stable (going back works too).
- Running downloads must finish first. New downloads use the new version at once; restart
  MAGPIE to use it for previews too.
- Re-running `setup.ps1` puts back the version pinned in `requirements.txt`.
- The **installed** MAGPIE (from `MAGPIE-Setup.exe`) has no pip: it downloads the same two files from PyPI itself,
  checks their SHA-256, tries them, and keeps them in `%LOCALAPPDATA%\MAGPIE\engine`.

### Diagnostics and the debug log
The **Engine** page also lists the versions of yt-dlp, yt-dlp-ejs, FFmpeg, Deno, Python and
WebView2, whether NVENC (GPU H.264) works, and whether yt-dlp sees the JavaScript runtime
and the YouTube challenge solver. **Copy debug log** / **Save debug log…** / **Show it** give you a
text you can attach to a bug report. It has the diagnostics, the safe settings and the end
of the log, with these removed: cookies and cookie file paths, your user name and user
folder, every folder name in paths (`D:\…\clip.mp4`), signed URL query strings, e-mail
addresses and IP addresses.

### Try the engine from the command line
```powershell
.\.venv\Scripts\python.exe -m magpie.cli diagnose
.\.venv\Scripts\python.exe -m magpie.cli info "<link>"
# a 30-second section for DaVinci Resolve (H.264 + PCM .mov, constant frame rate, max 1080p)
.\.venv\Scripts\python.exe -m magpie.cli download "<link>" --in 1:00 --out-point 1:30 --preset h264_pcm --quality 1080 --dest D:\Clips
# the whole video as an MP4, at most 1080p (short side)
.\.venv\Scripts\python.exe -m magpie.cli download "<link>" --preset h264 --quality 1080 --dest D:\Clips
# just the sound, as WAV 48 kHz 24-bit (or --preset mp3 / m4a)
.\.venv\Scripts\python.exe -m magpie.cli download "<link>" --in 1:00 --out-point 1:30 --audio --dest D:\Clips
# count the bytes a download pulls over the network
powershell -ExecutionPolicy Bypass -File scripts\measure-download.ps1 "<link>" --in 1:00 --out-point 1:30 --dest D:\Clips
```
Presets: Video `h264` (default), `original`; Edit in Resolve `h264_pcm`, `dnxhr_sq`, `dnxhr_hq`
(`resolve` still means `dnxhr_hq`); audio `wav`, `mp3`, `m4a`.
`--trim fast|precise` only changes `original`; every other preset is cut frame-accurately.
`--no-cover` skips embedding the thumbnail as cover art.

## Troubleshooting
| What you see | What to do |
|---|---|
| "MAGPIE is not set up yet" when starting | Run `setup.ps1` (see Setup). |
| Downloads from one site start failing ("unable to extract", "unsupported URL", HTTP 403) | **Engine → Update engine**. If stable doesn't fix it, try the **nightly** channel. |
| YouTube says "Sign in to confirm you're not a bot" | MAGPIE already tried IPv4, IPv6 and the embedded player by itself. Wait a while; if it still happens, set YouTube's login to Firefox (with a secondary account). |
| Instagram / X: "login required" or the post is empty | Set that platform's login to Firefox or a `cookies.txt` file. |
| "No JS runtime" / YouTube formats missing | Run `.\.venv\Scripts\python.exe -m magpie.cli diagnose`; Deno must be found. Re-run `setup.ps1` if it isn't. |
| A list skips items you want again | Turn off **Skip already downloaded**, or **Settings → View / Clear…** the download archive. Clearing keeps a backup (`archive.txt.bak` in the data folder). |
| The preview won't play | Use **Use YouTube's player** / **No preview**; the download still works. |
| Resolve won't import a file | Use the **Edit in Resolve** purpose (H.264 + PCM `.mov` or DNxHR), not Video. |
| Nothing happens when starting MAGPIE | It may already be open on another desktop; check the taskbar. The log is `%LOCALAPPDATA%\MAGPIE\logs\magpie.log`. |
| You need to report a bug | **Engine → Copy debug log** (already redacted) and paste it. |

## Dependencies, and why each one is here

### System tools (installed by `setup.ps1` via winget; winget checks each installer's SHA-256)
| Tool | License | Source | Why |
|---|---|---|---|
| Python 3.12 | PSF | `Python.Python.3.12` (python.org) | runs the backend |
| Node.js LTS | MIT | `OpenJS.NodeJS.LTS` | **build time only**: builds the UI into static files |
| Git | GPL-2.0 | `Git.Git` | version control |
| FFmpeg + ffprobe | GPL-3.0 (full build) | `Gyan.FFmpeg` (gyan.dev, linked from ffmpeg.org) | cutting, converting, merging, audio extraction |
| Deno | MIT | `DenoLand.Deno` | JavaScript runtime yt-dlp needs to solve YouTube's player challenges |
| Edge WebView2 | Microsoft | ships with Windows 11 | `pywebview` uses it to draw the app window. It is Microsoft's runtime, not a third-party download. |

### Python packages (PyPI, exact versions + SHA-256 hashes in `requirements*.txt`)
Top-level runtime packages. Everything else in `requirements.txt` is pulled in by these:
| Package | License | Why |
|---|---|---|
| `yt-dlp[default]` | Unlicense | the download engine. `[default]` adds `yt-dlp-ejs` (YouTube challenge solver), plus `brotli`, `certifi`, `mutagen`, `pycryptodomex`, `requests`, `urllib3`, `websockets` |
| `starlette` | BSD-3 | the local HTTP API. Used directly instead of FastAPI: current FastAPI requires `opentelemetry-api` (a telemetry library) and 6 other packages we don't need |
| `uvicorn` | BSD-3 | serves the API on 127.0.0.1 only (plain install, no `[standard]` extras) |
| `pywebview` | BSD-3 | native app window. On Windows it brings `pythonnet` + `clr_loader` (MIT, the bridge to WebView2), `bottle`, `proxy_tools`, `cffi`, `pycparser` |

### Only for making the installer (never part of MAGPIE itself, except PyInstaller's small starter)
| Tool | License | Source | Why |
|---|---|---|---|
| `pyinstaller` (+ `altgraph`, `pefile`, `packaging`, `pywin32-ctypes`, its hooks) | GPL-2.0 with an exception that lets the built app have any licence | PyPI, hashes in `requirements-package.txt`, installed only into `.venv-build` | makes `MAGPIE.exe` |
| Inno Setup 6 | Inno Setup License (free for non-commercial use; its makers ask for a paid licence when selling) | `JRSoftware.InnoSetup` (winget) | makes `MAGPIE-Setup.exe` |

### npm packages (the window UI; exact versions + integrity hashes in `frontend/package-lock.json`)
Installed with `npm ci --ignore-scripts` (no package install scripts run). 26 packages in total.
| Package | License | Why |
|---|---|---|
| `react`, `react-dom` | MIT | the UI |
| `hls.js` | Apache-2.0 | plays HLS preview streams (Twitch VODs, some X videos) |
| `vite` (build only) | MIT | bundles the UI into `frontend/dist` (brings `rolldown`, `lightningcss`, `postcss` and their prebuilt binaries) |
| `typescript`, `@types/react`, `@types/react-dom` (build only) | Apache-2.0 / MIT | type checking |
No UI kit, router or state library. `@vitejs/plugin-react` isn't needed: Vite 8 compiles JSX itself.

Dev-only: `pytest` (MIT) for tests, and `pip-audit` (Apache-2.0, maintained under PyPA)
for vulnerability checks.

Two notes on the supply chain:
- **`proxy_tools`** (MIT, a pywebview dependency) exists on PyPI only as source code, not
  as a prebuilt wheel. It is one ~200-line file (a proxy class taken from Werkzeug), and it
  was read in full before it was allowed. It is built using `setuptools` from the hashed
  `requirements-build.txt`, with `--no-build-isolation`, so pip can't fetch an unhashed
  build tool.
- The lock files are regenerated with `scripts\lock_requirements.py`, which uses only pip's
  own `--dry-run --report`.

### YouTube JavaScript challenges
Since yt-dlp 2025.11.12, YouTube downloads need a JS runtime (Deno) plus the
`yt-dlp-ejs` scripts. MAGPIE passes the exact Deno path to yt-dlp and leaves
`remote_components` **empty**, so yt-dlp never downloads JavaScript from npm or GitHub at
runtime. The solver comes from the pinned `yt-dlp-ejs` package. yt-dlp runs Deno with
`--no-remote --no-npm --no-prompt`. `magpie.cli diagnose` checks that the runtime and
solver are detected.

## Security and privacy
- **Local only.** The engine is a small web server on **127.0.0.1**, on a random port.
  Other computers can't reach it.
- It refuses requests with any other `Host` (DNS rebinding) or a foreign `Origin` (other
  websites in your browser), and needs a per-launch random token: a one-time start link
  becomes an HttpOnly, SameSite=Strict cookie, and API calls also send the token in a header.
- The preview proxy only serves random ids registered for a video you opened; it can't be
  asked for an arbitrary URL.
- **Local files** (Converter, Trimmer): the engine reads only files you chose (dialog, drop or a
  path you typed). The window refers to them by random ids, never by path; network shares
  and relative paths are refused. A converted file is written next to its original (or
  your folder) under a new name, never over an existing file.
- **Image Ripper**: it fetches only `http(s)` links of public sites. Before every request
  (and after every redirect, at most 5) the site's addresses are checked, and the
  connection goes to the address that was checked: nothing on this computer or your
  network (127.x, 10.x, 192.168.x, 169.254.x, IPv6 local, odd spellings like `2130706433`
  or `::ffff:127.0.0.1`), no user names in links. No cookies are sent; the page is sent
  as Referer; MAGPIE says who it is (its User-Agent names MAGPIE, not a browser). Sizes are capped (per image, per scan, in total) and every download checks
  the bytes to be a real image. The window shows scanned images only from MAGPIE's own
  cache by random ids, and SVGs only inside `<img>` (scripts in them never run). Deep scan
  and Browse it yourself use a private window without any bridge to MAGPIE; it blocks
  pop-ups (when browsing, a link meant for a new window opens in the same one), downloads,
  sound and requests to local addresses. The cache (`tmp\ripper` in the data folder) is deleted when you
  clear the scan, scan more pages or close MAGPIE.
- **Design Ripper**: the same fetcher and rules as the Image Ripper; it also fetches the page's
  font files (5 MB each, 40 per scan) only to read their names. Font links are built by MAGPIE
  from fixed templates (Google Fonts, Adobe Fonts, Fontshare), never taken from the page, and
  "Open on …" opens only those. A font file's designer and licence link are shown as text,
  never as links. Live previews of the page's shadows and gradients refuse anything with
  `url(...)`, so a preview never fetches anything.
- Each download runs in its own worker process; Cancel ends it (and ffmpeg) with `taskkill`
  and deletes its temporary files. Files are written only to the folders you choose and
  MAGPIE's temp folder; file names are sanitized.
- **No telemetry.** The only network traffic goes to the media sites (and the pages you scan), plus PyPI and GitHub
  for the daily version checks and PyPI for **Update engine**.
- **Update engine** runs exactly
  `python -m pip install --disable-pip-version-check --no-input --only-binary=:all: "yt-dlp[default]==<version>"`
  inside `.venv`, with a version number taken from PyPI's own JSON and checked against a
  strict pattern. Only prebuilt wheels are accepted, so no package build code runs.
  Unlike `setup.ps1`, this step can't check hashes, because the new version isn't in the
  lock file yet. It trusts PyPI over HTTPS, as `pip install -U` would.
- **Cookies**: only the choice and the file path are stored (`settings.json` in the data folder).
  MAGPIE never opens the file itself; yt-dlp reads it while a download runs. Note that
  yt-dlp may write refreshed cookies back to a `cookies.txt` you give it, as it does on the
  command line.
- **Logs** (`logs` in the data folder) are redacted: no cookies, auth headers, signed URL queries, user
  name or user folder.
- The clipboard watch is off by default. When on, it checks once a second whether the
  clipboard changed. It reads the text only then, and keeps it only if it is one supported
  link.

## Where things are stored
- `%LOCALAPPDATA%\MAGPIE\` (the portable version: `data\` in its own folder): settings, `history.db`, `archive.txt`, logs
  (redacted) and temp files. It stays on your computer; **About › Open data folder** opens it.
  Before 0.12.0 this was `data\` next to the code: the first start of 0.12.0 copies your
  settings, history and archive over and leaves the old folder untouched as a backup (with a
  `MOVED.txt` note); delete it once everything looks right. Set the environment variable
  `MAGPIE_DATA_DIR` to use another folder (the tests do).
- New installs suggest `Videos\MAGPIE` as the download folder; a folder you already chose stays.
- Finished downloads go only to the folders you choose.

## License
MAGPIE is free software under the **GNU General Public License v3.0**, see [`LICENSE`](LICENSE): use it, change it and
share it, but versions you share must stay open source under the same licence. It comes without any warranty.
The parts it is built from keep their own licences: see `THIRD-PARTY-NOTICES.txt`.
