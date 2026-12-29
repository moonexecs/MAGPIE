# PyInstaller recipe for the packaged MAGPIE (one folder). Run it through installer/build.py.
#
# Two programs share one _internal folder: MAGPIE.exe (window) and magpie-helper.exe (background
# jobs; needs a console program's stdin/stdout). yt-dlp is taken out of the archive and kept as
# files in _internal/engine, so "Update engine" can replace it (backend/magpie/packaged.py).
import importlib.metadata
import importlib.util
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent
STAGE = ROOT / "build" / "stage"            # made by build.py: engine/, frontend/, notices, version files
sys.path.insert(0, str(ROOT / "backend"))
from magpie import about

ENGINE = ("yt_dlp", "yt_dlp_ejs")
# A later yt-dlp may import any part of the standard library, so all of it goes in, except
# what makes no sense in an app (tests, Tk, the IDLE editor, pip's installer, ...).
SKIP = {"test", "tkinter", "_tkinter", "turtle", "turtledemo", "idlelib", "lib2to3", "ensurepip", "venv", "pydoc_data",
        "antigravity", "this", "_testcapi", "_testbuffer", "_testimportmultiple", "_testinternalcapi", "_testmultiphase",
        "_testconsole", "_testclinic", "_testsinglephase", "_ctypes_test", "_xxtestfuzz", "xxlimited", "xxlimited_35",
        "curses", "_xxsubinterpreters", "_xxinterpchannels", "__phello__", "__hello__"}
# (found by looking at the files: collect_submodules would import each one, which takes a minute)
stdlib = []
for name in sorted(sys.stdlib_module_names - SKIP):
    spec = importlib.util.find_spec(name)
    if spec:
        stdlib.append(name)
        for folder in spec.submodule_search_locations or []:
            for f in sorted(Path(folder).rglob("*.py")):
                parts = (name, *f.relative_to(folder).with_suffix("").parts)
                if not {"test", "tests", "idle_test", "__main__", "__pycache__", "curses"} & set(parts):
                    stdlib.append(".".join(parts).removesuffix(".__init__"))

metadata = []
for n in about.NOTICES:                      # the versions on the About page
    if n.get("package") and n["package"] not in ("yt-dlp", "yt-dlp-ejs"):
        try:
            metadata += copy_metadata(n["package"])
        except importlib.metadata.PackageNotFoundError:
            pass                             # Mutagen: not installed here on purpose

a = Analysis(
    [str(ROOT / "installer" / "entry.py")],
    pathex=[str(ROOT / "backend")],
    datas=[
        (str(ROOT / "frontend" / "dist"), "frontend/dist"),
        (str(STAGE / "package.json"), "frontend"),
        (str(STAGE / "THIRD-PARTY-NOTICES.txt"), "."),
        (str(ROOT / "LICENSE"), "."),
        (str(ROOT / "backend" / "magpie" / "assets" / "magpie.ico"), "magpie/assets"),
        (str(ROOT / "backend" / "magpie" / "design" / "google_fonts.json"), "magpie/design"),
        *metadata,
    ],
    hiddenimports=[*collect_submodules("magpie"), *collect_submodules("yt_dlp", on_error="ignore"), "yt_dlp_ejs",
                   "webview.platforms.edgechromium", "webview.platforms.winforms", *stdlib],
    excludes=["mutagen", "tkinter", "setuptools", "pip", "pkg_resources", "_pytest", "pytest", "PIL", "numpy",
              "webview.platforms.android", "webview.platforms.cef", "webview.platforms.cocoa", "webview.platforms.gtk",
              "webview.platforms.qt", "curl_cffi", "secretstorage", "magpie.cli"],
    noarchive=False,
)

def engine(name):
    return name.replace("\\", "/").split("/")[0].split(".")[0] in ENGINE

a.pure = [t for t in a.pure if not engine(t[0])]
# ... and the Android part of pywebview.
OTHER = ("pywebview-android.jar",)             # (win-arm64 and win-x86 must stay: pywebview looks for all three)
a.datas = [t for t in a.datas if not engine(t[0]) and not any(o in t[0] for o in OTHER)
           and ".dist-info/licenses" not in t[0].replace("\\", "/")            # all in THIRD-PARTY-NOTICES.txt
           and not t[0].endswith(("RECORD", "INSTALLER", "REQUESTED", "direct_url.json", "WHEEL", "top_level.txt"))]
a.binaries = [t for t in a.binaries if not any(o in t[0] for o in OTHER)]

pyz = PYZ(a.pure)
common = dict(exclude_binaries=True, upx=False, icon=str(ROOT / "backend" / "magpie" / "assets" / "magpie.ico"))
app = EXE(pyz, a.scripts, [], name="MAGPIE", console=False, version=str(STAGE / "version-MAGPIE.txt"), **common)
helper = EXE(pyz, a.scripts, [], name="magpie-helper", console=True, version=str(STAGE / "version-helper.txt"), **common)
COLLECT(app, helper, a.binaries, a.datas, name="MAGPIE", upx=False)
