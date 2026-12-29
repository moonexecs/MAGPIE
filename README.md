<div align="center">

<img src="backend/magpie/assets/logo.png" alt="MAGPIE logo" width="150">

# MAGPIE

**Download, trim, convert and touch up media, all in one simple Windows app.**

Free and open source. No ads, no account, no tracking.

### [⬇ Download the installer](https://github.com/moonexecs/MAGPIE/releases/latest/download/MAGPIE-Setup.exe) &nbsp;·&nbsp; [⬇ Download the portable version](https://github.com/moonexecs/MAGPIE/releases/latest/download/MAGPIE-Portable.zip)

For Windows 11 (64-bit) · [All releases](https://github.com/moonexecs/MAGPIE/releases)

<img src="docs/home.jpg" alt="MAGPIE's home screen with its five tools" width="800">

</div>

## Which one do I want?

| | Installer | Portable |
|---|---|---|
| **Best for** | Most people | Trying it without installing anything |
| **To start** | Run `MAGPIE-Setup.exe` | Unzip the whole folder, then open `MAGPIE.exe` |
| **To update** | Run the new installer over the old one | Unzip the new version and move your old `data` folder into it |
| **To remove** | Uninstall it in Windows' settings | Delete the folder |

Your settings and history stay when you update. MAGPIE tells you when a new version is out.

> [!NOTE]
> **Windows may say "Windows protected your PC".** That's because MAGPIE is new and isn't signed with a paid certificate.
> Click **More info**, then **Run anyway**.

## What it does

### Downloader
Paste a link from **YouTube, Twitch, TikTok, X, Instagram or SoundCloud**. Save the whole thing, or mark just the part
you want. Playlists and lists of links work too.

### Trimmer
Cut your own clips down to the good part. **Discord ready** keeps the file under the size limit you pick, and you can
merge several clips into one video.

<img src="docs/trimmer.jpg" alt="The Trimmer with a part of a clip marked on the timeline" width="800">

### Converter
Turn videos, pictures and audio into the format you need, many at a time. It also makes **GIFs** from videos, with
trimming, speed, crop and size.

### Website Ripper
Paste a web page to save its images, or to see the colours and fonts it uses.

### Touch Up
Quick picture fixes without a big editor: remove a plain background, recolour a logo, crop, resize, draw, and work
with layers.

<img src="docs/touch-up.jpg" alt="Touch Up with a logo open on a transparent background" width="800">

## Good to know

- **Drag and drop works everywhere.** Drop a file on a tool's name to open it there, or drag a picture straight from your browser.
- **Your files are safe.** MAGPIE never overwrites an existing file.
- **A site stopped working?** Open **Engine** and press **Update engine**. Sites change often, and that usually fixes it.
- **A post needs a login?** Pick Firefox or a `cookies.txt` file for that site in **Settings**.
- **Found a bug?** [Open an issue](https://github.com/moonexecs/MAGPIE/issues) and paste the text from **Engine › Copy debug log**.
  It leaves out your name, folders and logins.

Please only download what you have the right to use. MAGPIE doesn't get around DRM or paywalls, so Spotify isn't supported.

---

## Is it safe?

You don't have to take my word for it, because all the code is here.

- **It runs on your computer.** Your files are never uploaded.
- **No telemetry.** MAGPIE goes online for the links and pages you open, and to check for updates once a day at most
  (PyPI for the download engine, GitHub for MAGPIE). You can turn both checks off.
- **No administrator rights** are needed, not even to install it.
- **Nothing updates by itself.** You always press the button.
- **You can check your download.** Each release has a `SHA256SUMS.txt`. Compare it with what PowerShell gives you:
  ```powershell
  Get-FileHash .\MAGPIE-Setup.exe
  ```

<details>
<summary><b>Security details</b></summary>

- The window talks to a small server on `127.0.0.1`, on a random port. Other computers can't reach it. It refuses other
  websites, and every start uses a new random key.
- The Website Ripper only fetches public web addresses, never your computer or home network, and checks this again after
  every redirect. It sends no cookies.
- Pages opened by **Deep scan** and **Browse it yourself** run in a private window that has no access to MAGPIE. Its
  cookies are gone when it closes.
- Engine updates come from PyPI. In the installed and portable versions, the SHA-256 checksum is verified and the new
  engine is tried before MAGPIE switches to it.
- MAGPIE stores only your choice of login and the path of a `cookies.txt`, never the cookies. The download engine, yt-dlp,
  reads them while a download runs, and may save refreshed cookies back to a `cookies.txt`.
- Logs leave out cookies, your user name, your user folder and the private parts of links.

</details>

<details>
<summary><b>Where MAGPIE keeps its data</b></summary>

- **Installer:** `%LOCALAPPDATA%\MAGPIE`
- **Portable:** the `data` folder next to `MAGPIE.exe`

That's settings, history, logs and temporary files. Downloads go to the folder you choose, `Videos\MAGPIE` to begin with.

</details>

## For developers

The backend is Python (Starlette and pywebview), the window is React and TypeScript, and the heavy lifting is done by
[yt-dlp](https://github.com/yt-dlp/yt-dlp), [FFmpeg](https://ffmpeg.org) and [Deno](https://deno.com).

<details>
<summary><b>Run it from source</b></summary>

In PowerShell, in the project folder:

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

It asks before it installs any missing tool (Python, Node.js, FFmpeg, Deno), then sets everything up. Start MAGPIE with
`MAGPIE.bat`.

| Folder | What's inside |
|---|---|
| `backend/magpie` | the app: server, downloads, conversions |
| `frontend/src` | the window |
| `backend/tests`, `frontend/tests` | the tests (`pytest` and `node --test`) |
| `installer` | `build.py` makes the installer and the portable zip |

Python and npm packages are pinned to exact versions with checksums.

</details>

## License

MAGPIE is free software under the [GNU GPL v3.0](LICENSE). You can use it, change it and share it, as long as versions
you share stay open source too. It comes without any warranty.

The projects it's built on keep their own licenses, listed in [THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt).
