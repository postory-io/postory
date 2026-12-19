"""Running ``ffmpeg`` and ``ffprobe`` (``back/Dockerfile*``) for the edits of videos and audio: one place for the
command's shape, its time limit and what is logged. A caller turns :class:`FfmpegFailed` into its own refusal."""

from __future__ import annotations

import logging
import os
import subprocess
from typing import Optional

logger = logging.getLogger(__name__)

#: A user's audio is read as one of these (``-format_whitelist``): left to guess by content, ffmpeg takes an uploaded
#: file that is really a playlist for one and opens the addresses in it.
AUDIO_FORMATS = "mp3,mov,wav,ogg,aac,flac"


class FfmpegFailed(Exception):
    """``code``: ``missing`` (not in this image), ``timeout`` or ``refused`` (it could not read or write the file)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess:
    """The command's result, whatever its return code; :class:`FfmpegFailed` ``missing`` or ``timeout``."""
    try:
        return subprocess.run(cmd, capture_output=True, timeout=timeout, check=False, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        logger.error("%s is not installed in this image", cmd[0], extra={"failure_kind": "ffmpeg"})
        raise FfmpegFailed("missing") from None
    except subprocess.TimeoutExpired:
        logger.error("%s took over %ss", cmd[0], timeout, extra={"failure_kind": "ffmpeg"})
        raise FfmpegFailed("timeout") from None


def write(args: list[str], out: str, what: str, *, timeout: float, made: Optional[str] = None) -> None:
    """``ffmpeg <args> out``, at a low priority. ``made``: the file to look for where ``out`` is a pattern of several."""
    done = run(["nice", "-n", "10", "ffmpeg", "-nostdin", "-v", "error", *args, "-y", out], timeout)
    made = made or out
    if done.returncode != 0 or not os.path.exists(made) or os.path.getsize(made) == 0:
        logger.error("%s refused: %s", what, (done.stderr or b"")[-400:].decode("utf-8", "replace"),
                     extra={"failure_kind": "ffmpeg"})
        raise FfmpegFailed("refused")


__all__ = ["AUDIO_FORMATS", "FfmpegFailed", "run", "write"]
