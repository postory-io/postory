"""How the worker writes a picture anew (H.264, ``ffmpeg``): within the memory its container has.

celery-worker's cap is 2 GiB and its own processes hold ~0.5 of it. Left to itself ffmpeg starts a thread set per CPU
it sees (the host's 6, not the 2 it may use), each holding frames: one 4K phone clip took 1.9 GiB, 1.1 with:
data:`READ` and :data:`H264`, in the same time (measured 2026-12-16). Two such at once still pass the cap,
so every picture written in a container takes its turn (:func:`one_at_a_time`). Clips opened together add ~350 MiB each:
write them one after another (``edit.write_anew``). A copy (``-c copy``) decodes nothing and needs none of this.
"""

from __future__ import annotations

import fcntl
import os
import tempfile
import time
from contextlib import contextmanager
from typing import Iterator

from app.services.videos.generate import VideoFailure

#: Before a clip's ``-i``.
READ = ("-threads", "2")
#: The picture's codec; the caller adds its ``-crf``.
H264 = ("-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-threads", "2", "-x264-params",
        "sync-lookahead=0")
#: The largest frame written as it is, in pixels: 4K (cinema's 4096 wide too). Memory grows with the frame.
MAX_FRAME = 4096 * 2304
#: The longest wait for another clip being written; the task's limit (``tasks.videos``) holds it and the writing.
WAIT_S = 240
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


__all__ = ["H264", "MAX_FRAME", "READ", "one_at_a_time", "within"]
