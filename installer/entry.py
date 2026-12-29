"""Start of both programs in the packaged MAGPIE: MAGPIE.exe (no arguments: the window) and
magpie-helper.exe (worker | deep | try-engine <folder> | check). See backend/magpie/packaged.py."""
import sys

from magpie import packaged

packaged.activate()


def try_engine(folder: str) -> int:
    import compileall
    compileall.compile_dir(folder, quiet=2)
    import yt_dlp
    import yt_dlp_ejs  # noqa: F401
    with yt_dlp.YoutubeDL({"quiet": True}) as y:
        y.get_info_extractor("Youtube")
    print(yt_dlp.version.__version__)
    return 0


def window() -> int:
    from magpie import config
    if config.PORTABLE:                       # its data lives next to it, so that folder must be writable
        try:
            config.ensure_dirs()
        except OSError:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, "The portable MAGPIE keeps its settings in its own folder, and Windows "
                                             "doesn't allow writing there.\n\nMove the whole MAGPIE folder somewhere else, "
                                             "for example to your Documents or a USB stick, and start it again.", "MAGPIE", 0x30)
            return 1
    try:
        packaged.unblock()
        from magpie.__main__ import main
        return main()
    except Exception as e:                    # no console to show it: a message box, and the log
        import ctypes
        import logging
        logging.getLogger("magpie").exception("MAGPIE couldn't start")
        ctypes.windll.user32.MessageBoxW(None, f"MAGPIE couldn't start.\n\n{type(e).__name__}: {e}\n\n"
                                         f"Details: {config.LOG_DIR / 'magpie.log'}", "MAGPIE", 0x10)
        return 1


def run(args: list[str]) -> int:
    role = args[0] if args else ""
    if role == "worker":
        from magpie.worker import main
        return main()
    if role == "deep":
        from magpie.ripper.deep import main
        return main()
    if role == "try-engine":
        return try_engine(args[1])
    if role == "check":                       # installer/build.py: is everything it needs inside?
        from magpie import diagnostics
        print(diagnostics.as_text(diagnostics.collect()))
        return 0
    return window()


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
