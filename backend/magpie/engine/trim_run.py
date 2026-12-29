"""
Run one planned Trimmer output (engine/trim_local.py) with ffmpeg: the passes,
the size check and the one retry. Used by the Clip Trimmer's jobs
(worker.run_trim) and by the Downloader's "Discord ready" downloads
(engine/sections.py fits the fetched part with the same code).

    warnings = run_output(out_plan, src, out, tmp, ffmpeg, progress, cancel)

out_plan is a TrimOutput as a dict (dataclasses.asdict, or the JSON the worker
got). The finished file is `out`; it stays in the caller's temp folder.

Discord ready ("fit"): the file must come out at most limit_bytes. If it's
over, it is encoded once more at 90 % of the video bitrate (the plan's "retry"),
and if that is still over, OutputError says the real size.
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Callable

from . import trim_local as T
from .ffmpeg import FFmpegError, run_ffmpeg


class OutputError(Exception):
    """A plain message for the user, plus ffmpeg's last lines for the log/Details."""

    def __init__(self, message: str, detail: str = ""):
        super().__init__(message)
        self.message, self.detail = message, detail


def run_output(out_plan: dict[str, Any], src: str | Path | list[str | Path], out: Path, tmp: Path, ffmpeg: str,
               progress: Callable[[dict[str, Any]], None] | None, cancel: threading.Event | None,
               copying: bool = False, label: str = "Encoding") -> list[str]:
    """
    Make `out` from `src` as the plan says. Returns warnings for the job (e.g. "the
    first try was over the size"). Raises OutputError, or ffmpeg.Cancelled.
      src       the file, or the files of a merge in order (trim_local.plan_merge)
      copying   the Original preset (the progress label says "Copying")
      label     the progress label of a one-pass encode
    """
    duration = out_plan.get("duration")
    passlog = tmp / "pass"
    concat = None
    if out_plan.get("concat_copy"):
        concat = tmp / "segments.txt"
        concat.write_text(T.concat_list_text(src, out_plan["segments"], out_plan.get("src_index")), encoding="utf-8")

    def encode(retry: bool) -> None:
        pass1 = (out_plan.get("retry") or {}).get("pass1") if retry else out_plan.get("pass1")
        again = "Again at 90 %: " if retry else ""
        try:
            if pass1:
                run_ffmpeg(ffmpeg, T.command(out_plan, src, out, passlog=passlog, pass_no=1, retry=retry),
                           duration=duration, progress=progress, stage="convert", cancel=cancel,
                           label=f"{again}Pass 1 of 2")
            run_ffmpeg(ffmpeg, T.command(out_plan, src, out, passlog=passlog, retry=retry, concat_list=concat),
                       duration=duration, progress=progress, stage="convert", cancel=cancel,
                       label=f"{again}{'Pass 2 of 2' if pass1 else ('Copying' if copying else label)}")
        except FFmpegError as e:
            raise OutputError("ffmpeg couldn't make this clip.", e.stderr_tail[-1500:]) from e
        if not out.is_file() or out.stat().st_size == 0:
            raise OutputError("ffmpeg finished but wrote nothing.")

    warnings: list[str] = []
    encode(False)
    limit = out_plan.get("limit_bytes")
    if limit and out.stat().st_size > limit:
        first = out.stat().st_size
        if not out_plan.get("retry"):
            raise OutputError(f"The clip came out at {first / 1e6:.2f} MB, over {limit / 1e6:g} MB.")
        out.unlink()
        encode(True)
        if out.stat().st_size > limit:
            raise OutputError(f"Even the second try came out at {out.stat().st_size / 1e6:.2f} MB, over "
                              f"{limit / 1e6:g} MB. Cut it shorter or pick a bigger size.")
        warnings.append(f"The first try was {first / 1e6:.2f} MB (over {limit / 1e6:g} MB), so it was encoded "
                        f"again at 90 % ({out_plan['retry'].get('summary', '')}).")
    return warnings
