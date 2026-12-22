"""How the worker writes a picture anew (H.264, ``ffmpeg``): within the memory its container has.

celery-worker's cap is 2 GiB and its own processes hold ~0.5 of it. Left to itself ffmpeg starts a thread set per CPU
it sees (the host's 6, not the 2 it may use), each holding frames: one 4K phone clip took 1.9 GiB, 1.1 with:
data:`READ` and :data:`H264`, in the same time (measured 2026-12-16). Two such at once still pass the cap,
so every picture written in a container takes its turn (:func:`one_at_a_time`). Clips opened together add ~350 MiB each:
write them one after another (``edit.write_anew``). A copy (``-c copy``) decodes nothing and needs none of this.
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import tempfile
import time
from contextlib import contextmanager
from typing import Iterator

from app.services import ffmpeg
from app.services.videos.generate import VideoFailure

logger = logging.getLogger(__name__)

#: Before a clip's ``-i``.
READ = ("-threads", "2")
#: The picture's codec; the caller adds its ``-crf``.
H264 = ("-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-threads", "2", "-x264-params",
        "sync-lookahead=0")
#: The largest frame written as it is, in pixels: 4K (cinema's 4096 wide too). Memory grows with the frame.
MAX_FRAME = 4096 * 2304
#: The longest wait for another clip being written; the task's limit (``tasks.videos``) holds it and the writing.
WAIT_S = 240
#: A finished clip made playable inside the poll task's own limit (``tasks.videos``, 240 s with the download): the wait
#: for the turn, then the writing (30 s of 1080p: 13 s of it, measured 2026-12-22).
PLAYABLE_WAIT_S = 45
PLAYABLE_TIMEOUT_S = 120
_LOCK = os.path.join(tempfile.gettempdir(), "postory-video-encode.lock")


def within(side: int) -> str:
    """A ``-vf`` scale that brings a larger picture down to ``side`` at its long side and leaves any other as it is."""
    return f"scale='min({side},iw)':'min({side},ih)':force_original_aspect_ratio=decrease:force_divisible_by=2"


@contextmanager
def one_at_a_time(wait_s: float = WAIT_S) -> Iterator[None]:
    """This container's one turn to write a picture; ``VideoFailure`` ``timeout`` when it does not come in ``wait_s``.
    A file lock: the memory is the container's, and the system frees it with a worker that dies."""
    fd = os.open(_LOCK, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        until = time.monotonic() + wait_s
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= until:
                    raise VideoFailure("timeout") from None
                time.sleep(0.25)
        yield
    finally:
        os.close(fd)


def _plays_everywhere(path: str) -> bool:
    """H.264 in 8-bit 4:2:0, or a file ``ffprobe`` cannot tell of (left as it is)."""
    done = ffmpeg.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name,pix_fmt",
                       "-of", "json", "-f", "mov", path], 30)
    try:
        streams = json.loads(done.stdout or b"{}").get("streams") or []
    except ValueError:
        streams = []
    if done.returncode != 0 or not streams:
        return True
    return streams[0].get("codec_name") == "h264" and streams[0].get("pix_fmt") in ("yuv420p", "yuvj420p")


def playable(path: str, size: int) -> int:
    """A model's finished clip at ``path`` in a picture every browser and network takes; its size in bytes.

    Seedance 2.6 gives 1080p as 10-bit HEVC at 32 Mbit/s: X refuses it, some browsers show no
    picture. Such a clip is written anew as H.264, its sound copied; any other stays byte for byte. One that cannot be
    written stays as it came: the user paid for it. ``VideoFailure`` ``timeout`` (tried again at the next poll) when
    the container's turn does not come."""
    out = f"{path}.h264.mp4"
    try:
        if _plays_everywhere(path):
            return size
        with one_at_a_time(PLAYABLE_WAIT_S):
            ffmpeg.write([*READ, "-f", "mov", "-i", path, "-map", "0:v:0", "-map", "0:a:0?", *H264, "-crf", "18",
                          "-c:a", "copy", "-movflags", "+faststart"], out, "AI video: the clip made playable",
                         timeout=PLAYABLE_TIMEOUT_S)
        os.replace(out, path)
        return os.path.getsize(path)
    except ffmpeg.FfmpegFailed:  # logged there
        return size
    finally:
        if os.path.exists(out):
            os.remove(out)


__all__ = ["H264", "MAX_FRAME", "READ", "one_at_a_time", "playable", "within"]
