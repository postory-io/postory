"""A video longer than one job of an upscaler takes: split into parts, each made 1080p at the same
time, joined back into one video — one request, one price, one result, on every surface (``videos.upscale``).

* :func:`split` (the submit): the video's picture cut into ``Upscaler.parts`` pieces at its own key frames, the streams
  copied. Where its key frames leave a piece too long (a clip with one key frame), the picture is written once more with
  a key frame at each even cut, and cut there. The pieces carry no sound.
* :func:`join` (the finalize): the 1080p pieces one after another, copied, with the original's own sound over the
  whole — so no piece's edge is heard and the lips stay in step.

The row keeps every part's job in ``part_job_ids``, joined by :data:`SEPARATOR`. A part that fails fails the whole
upscale: nothing is stored or charged.
"""

from __future__ import annotations

import os
from typing import Optional, Sequence

from app.services.videos import encode
from app.services.videos.catalog.base import REFERENCE_SECONDS_SLACK
from app.services.videos.edit import MOV, _ffmpeg, differs, key_frames, probe
from app.services.videos.generate import VideoFailure

#: Between the jobs' ids of one row.
SEPARATOR = ","
#: No part is shorter than this: an upscaler given a frame or two has nothing to work on.
MIN_PART_S = 1.0
#: The picture written again for a video no key frame cuts well: near lossless, quick (it is enlarged next).
ENCODE = (*encode.H264, "-crf", "12")
ENCODE_TIMEOUT_S = 180


def plan(frames: Sequence[float], seconds: float, count: int, longest: float) -> Optional[list[float]]:
    """The ``count - 1`` key frames to cut at, each the nearest to an even cut that leaves every part within ``longest``;
    None when the key frames allow none."""
    longest += REFERENCE_SECONDS_SLACK
    cuts: list[float] = []
    last = 0.0
    for left in range(count - 1, 0, -1):
        even = last + (seconds - last) / (left + 1)
        fits = [f for f in frames if last + MIN_PART_S <= f <= last + longest
                and MIN_PART_S * left <= seconds - f <= longest * left]
        if not fits:
            return None
        last = min(fits, key=lambda f: abs(f - even))
        cuts.append(last)
    return cuts


def _cut(path: str, cuts: Sequence[float], workdir: str) -> list[str]:
    """``path``'s picture cut at these key frames, copied: every frame in exactly one piece."""
    first = os.path.join(workdir, "piece-000.mp4")
    _ffmpeg([*MOV, "-i", path, "-map", "0:v:0", "-c", "copy", "-f", "segment", "-segment_format", "mp4",
             "-segment_times", ",".join(f"{c - 0.005:.3f}" for c in cuts), "-reset_timestamps", "1"],
            os.path.join(workdir, "piece-%03d.mp4"), "the split", made=first)
    return [os.path.join(workdir, f"piece-{n:03d}.mp4") for n in range(len(cuts) + 1)]


def split(path: str, seconds: float, count: int, longest: float, workdir: str) -> list[str]:
    """The video at ``path`` as ``count`` files of at most ``longest`` seconds (module docstring)."""
    cuts = plan(key_frames(path), seconds, count, longest)
    if cuts is None:
        even = [seconds * n / count for n in range(1, count)]
        again = os.path.join(workdir, "keyed.mp4")
        with encode.one_at_a_time():
            _ffmpeg([*encode.READ, *MOV, "-i", path, "-map", "0:v:0", *ENCODE, "-force_key_frames",
                     ",".join(f"{c:.3f}" for c in even)], again, "the split's key frames", timeout=ENCODE_TIMEOUT_S)
        path = again
        cuts = plan(key_frames(path), seconds, count, longest + 0.1)  # the frame at or just after each cut
    if cuts is None:
        raise VideoFailure("edit_failed")
    pieces = _cut(path, cuts, workdir)
    if not all(os.path.exists(p) and os.path.getsize(p) for p in pieces):
        raise VideoFailure("edit_failed")
    return pieces


def join(pieces: Sequence[str], original: str, out: str, workdir: str) -> int:
    """The 1080p ``pieces`` as one video at ``out`` with ``original``'s sound; its bytes. ``provider_failed`` when the
    upscaler gave parts of unlike sizes or formats."""
    facts = [probe(p) for p in pieces]
    if differs([type(f)(f.video, None, f.width, f.height) for f in facts]):
        raise VideoFailure("provider_failed")
    sound = probe(original).audio
    listing = os.path.join(workdir, "pieces.txt")
    with open(listing, "w", encoding="utf-8") as fh:
        for path in pieces:
            fh.write(f"file '{os.path.basename(path)}'\n")  # our own names: no quote to escape
    _ffmpeg(["-f", "concat", "-format_whitelist", "concat,mov", "-i", listing, *MOV, "-i", original, "-map", "0:v:0",
             "-map", "1:a:0?", "-c:v", "copy", *(("-c:a", "copy") if sound and sound[0] == "aac" else
                                                 ("-c:a", "aac", "-b:a", "192k")),
             "-movflags", "+faststart"], out, "the join of the 1080p parts")
    return os.path.getsize(out)


__all__ = ["SEPARATOR", "join", "plan", "split"]
