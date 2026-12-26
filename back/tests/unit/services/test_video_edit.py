"""Editing videos: ``services/videos/edit`` — join, trim, cut and replace as one list of parts,
copied, or written anew where no key frame is near a cut, on real files; each result must decode with no error."""

from __future__ import annotations

import shutil
import subprocess
import uuid

import pytest
from fastapi import HTTPException

from app.services.videos import edit, references
from app.services.videos.generate import VideoFailure
from app.services.videos.models import EDIT_MODEL, expected_seconds, model_label

needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="ffmpeg is not in this image")
A = "00000000-0000-0000-0000-00000000000a"
B = "00000000-0000-0000-0000-00000000000b"


def _clip(path, *, size="320x568", rate=24, tone=440, sound=True, seconds=4, gop=24, profile="high", hz=48000):
    cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc=size={size}:rate={rate}:duration={seconds}"]
    if sound:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency={tone}:duration={seconds}:sample_rate={hz}", "-c:a", "aac",
                "-shortest"]
    subprocess.run([*cmd, "-c:v", "libx264", "-profile:v", profile, "-g", str(gop), "-keyint_min", str(gop),
                    "-sc_threshold", "0", "-pix_fmt", "yuv420p", "-y", str(path)], check=True)
    return str(path)


def _clean(path) -> bool:
    """The file decodes start to end with no error (what a copy of unlike streams breaks), and its pictures come in
    rising time, none twice (what an MP4 concat of cuts breaks). The null muxer's own timestamp notes, written when
    it rounds times to its frame rate, are no decode error."""
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "null", "-"], capture_output=True, text=True)
    errors = [line for line in out.stderr.splitlines() if line.strip() and "to muxer" not in line]
    frames = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=pts_time",
                             "-of", "csv=p=0", path], capture_output=True, text=True, check=True)
    times = [float(t.strip(",")) for t in frames.stdout.split() if t.strip(",")]
    return out.returncode == 0 and not errors and all(b > a for a, b in zip(times, times[1:]))


def _part(ref_id=A, start=None, end=None, seconds=4.0):
    return edit.Part(references.VideoRef("library", uuid.UUID(ref_id), seconds), start, end)


def _lengths(monkeypatch, seconds=4.0):
    monkeypatch.setattr(references, "validate", lambda db, user_id, refs: [
        references.VideoRef(r.kind, r.id, seconds) for r in refs])


def test_an_edit_is_labelled_and_quick():
    assert edit.is_edit(EDIT_MODEL) and not edit.is_edit("google/veo-3.1-lite")
    assert model_label(EDIT_MODEL) == "Edited video"
    assert expected_seconds(EDIT_MODEL, 30, "1080p") == 12  # not a model's minutes


def test_shape_and_resolution_follow_the_first_clip():
    assert edit.shape(720, 1280) == "9:16" and edit.shape(1280, 720) == "16:9" and edit.shape(1000, 1000) == "1:1"
    assert edit.shape(None, None) == "16:9" and edit.resolution_of(720, 1280) == "720p"


def test_the_kind_comes_from_the_parts():
    assert edit.kind_of([_part(), _part(B)]) == "join"
    assert edit.kind_of([_part(start=1, end=2)]) == "trim"
    assert edit.kind_of([_part(end=1), _part(start=3)]) == "cut"
    assert edit.kind_of([_part(end=1), _part(B), _part(start=3)]) == "replace"


def test_parts_round_trip_through_the_row():
    parts = [_part(end=1.5), _part(B), _part(start=3)]
    assert edit.stored([p.as_json() for p in parts]) == parts


def test_malformed_parts_are_refused_before_anything_is_read():
    for bad, code in (({"kind": "library", "id": "nope"}, "reference_unavailable"),
                      ({"kind": "url", "id": A}, "reference_unavailable"),
                      ({"kind": "library", "id": A, "start": -1}, "edit_range_invalid"),
                      ({"kind": "library", "id": A, "start": 5, "end": 3}, "edit_range_invalid"),
                      ({"kind": "library", "id": A, "end": "soon"}, "edit_range_invalid")):
        with pytest.raises(HTTPException) as exc:
            edit._parse([bad])
        assert exc.value.detail["code"] == code


def test_checked_parts(monkeypatch):
    _lengths(monkeypatch, 4.0)
    whole = {"kind": "library", "id": A}
    for items, code in (([], "edit_nothing"), ([whole], "edit_nothing"),
                        ([whole] * (edit.MAX_PARTS + 1), "edit_too_many"),
                        ([{**whole, "start": 4.5}], "edit_range_invalid"),
                        ([{**whole, "start": 3.8}], "edit_range_invalid")):  # under half a second left
        with pytest.raises(HTTPException) as exc:
            edit.checked(None, "user", items)
        assert exc.value.detail["code"] == code
    assert edit.checked(None, "user", [whole, whole])[1].whole  # one clip may come twice
    [trim] = edit.checked(None, "user", [{**whole, "start": 1, "end": 99}])  # an end past it is its end
    assert (trim.start, trim.end, trim.seconds) == (1.0, None, 3.0)
    [start_zero] = edit.checked(None, "user", [{**whole, "start": 0, "end": 2}])
    assert (start_zero.start, start_zero.end) == (None, 2.0)


def test_what_keeps_clips_from_one_copy():
    big = edit.Streams(("h264", 1280, 720, "yuv420p", 0), ("aac", "48000", 2), 1280, 720)
    other_rate = edit.Streams(("h264", 1280, 720, "yuv420p", 0), ("aac", "48000", 2), 1280, 720)
    small = edit.Streams(("h264", 640, 640, "yuv420p", 0), ("aac", "48000", 2), 640, 640)
    turned = edit.Streams(("h264", 1280, 720, "yuv420p", 90), ("aac", "48000", 2), 1280, 720)
    vp9 = edit.Streams(("vp9", 1280, 720, "yuv420p", 0), ("aac", "48000", 2), 1280, 720)
    sound32 = edit.Streams(("h264", 1280, 720, "yuv420p", 0), ("aac", "32000", 2), 1280, 720)
    silent = edit.Streams(("h264", 1280, 720, "yuv420p", 0), None, 1280, 720)
    assert edit.differs([big, other_rate, silent]) is None
    assert edit.differs([big, small]) == "size" and edit.differs([big, turned]) == "size"
    assert edit.differs([big, vp9]) == "format" and edit.differs([big, sound32]) == "sound"


def test_a_start_moves_to_the_nearest_key_frame_or_fails():
    frames = [0.0, 2.0, 4.0, 6.0]
    assert edit.snap(4.9, frames, 8.0) == 4.0 and edit.snap(5.1, frames, 8.0) == 6.0
    with pytest.raises(VideoFailure) as exc:
        edit.snap(5.0, [0.0], 8.0)  # one key frame, at the start
    assert exc.value.code == "edit_cut_not_possible"


def test_the_chat_line_says_what_will_be_made():
    from app.agents.graph.agent_v2.video_edit_adapters import clock, line

    assert clock(5) == "0:05" and clock(62.5) == "1:02.5"
    assert clock(59.97) == "1:00" and clock(119.98) == "2:00"  # never "0:60"
    part = {"kind": "chat_video", "id": A, "seconds": 15}
    assert line([{**part, "n": 1}, {**part, "id": B, "n": 2}]).startswith("Joining Video 1 and Video 2 into one video")
    assert line([{**part, "n": 1, "start": 5, "end": 8}]).startswith("Trimming Video 1 to about 0:05–0:08")
    assert line([{**part, "n": 1, "end": 1}, {**part, "id": B, "n": 2}, {**part, "n": 1, "start": 10}]) == (
        "Making one video from Video 1 0:00–0:01, Video 2, Video 1 0:10–0:15 · free · up to a minute "
        "or two")


@needs_ffmpeg
def test_join_trim_cut_and_replace_decode_clean(tmp_path):
    a = _clip(tmp_path / "a.mp4", seconds=6)
    b = _clip(tmp_path / "b.mp4", tone=880, seconds=2)
    assert edit.key_frames(a)[:3] == [0.0, 1.0, 2.0]
    work = str(tmp_path)
    # trim 2-4: a copy of the key frame at 2 to 4
    piece, real = edit.cut(a, _part(start=2, end=4, seconds=6), str(tmp_path / "trim.mp4"))
    assert real.start == 2.0 and abs(real.end - 4.0) < 0.15 and _clean(piece)
    # replace 1-3 of a with b: [a 0-1, b, a 3-]
    head, _ = edit.cut(a, _part(end=1, seconds=6), str(tmp_path / "head.mp4"))
    tail, tail_part = edit.cut(a, _part(start=3, seconds=6), str(tmp_path / "tail.mp4"))
    assert tail_part.start == 3.0 and tail_part.end is None
    out = str(tmp_path / "replaced.mp4")
    edit.concat([head, b, tail], out, work, cuts=True)
    assert abs(edit.seconds_of(out) - 6.0) < 0.5 and _clean(out)  # a cut's end runs to its last B-frame
    assert edit.probe(out).video == edit.probe(a).video  # copied, never re-encoded


@needs_ffmpeg
def test_a_turned_phone_clip_keeps_its_turn_through_a_cut(tmp_path):
    flat = _clip(tmp_path / "flat.mp4", seconds=4)
    turned = str(tmp_path / "turned.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-display_rotation", "90", "-i", flat, "-c", "copy", "-y", turned],
                   check=True)
    rotation = edit.probe(turned).video[4]
    assert rotation == 90
    head, _ = edit.cut(turned, _part(end=2, seconds=4), str(tmp_path / "head.mp4"))
    tail, _ = edit.cut(turned, _part(start=3, seconds=4), str(tmp_path / "tail.mp4"))
    out = str(tmp_path / "cut.mp4")
    edit.concat([head, tail], out, str(tmp_path), cuts=True, rotation=rotation)
    assert edit.probe(out).video[4] == 90 and _clean(out)


def _make(monkeypatch, tmp_path, parts, files):
    """``edit.make`` over local files, one per part."""
    monkeypatch.setattr(edit, "_download", lambda *a: (files, [references.Source(
        "k", 6.0, width=320, height=568, origin="ai") for _ in files]))
    work = tmp_path / "work"
    work.mkdir()
    return edit.make(None, "user", parts, str(work))


@needs_ffmpeg
def test_a_clip_with_no_key_frame_near_is_cut_at_the_exact_second(tmp_path, monkeypatch):
    """12-14: an AI clip with a key frame every ~10 s refused a cut at 16 and at 8 s (``edit_cut_not_possible``)."""
    a = _clip(tmp_path / "a.mp4", seconds=6, gop=1000)
    made = _make(monkeypatch, tmp_path, [_part(start=3.5, seconds=6)], [a])
    assert made.parts[0].start == 3.5 and abs(made.seconds - 2.5) < 0.1 and _clean(made.path)
    assert made.streams.audio is not None
    (tmp_path / "work").rename(tmp_path / "first")
    silent = _clip(tmp_path / "b.mp4", seconds=2, sound=False, gop=1000)
    joined = _make(monkeypatch, tmp_path, [_part(end=1, seconds=6), _part(B, seconds=2), _part(start=4, seconds=6)], [a, silent, a])
    assert abs(joined.seconds - 5) < 0.15 and _clean(joined.path) and joined.streams.audio is not None


@needs_ffmpeg
def test_a_long_upload_is_never_written_anew(tmp_path, monkeypatch):
    a = _clip(tmp_path / "a.mp4", seconds=6, gop=72)
    monkeypatch.setattr(edit, "ANEW_MAX_WORK", 1)
    monkeypatch.setattr(edit, "write_anew", lambda *a, **k: pytest.fail("written anew"))
    assert _make(monkeypatch, tmp_path, [_part(start=4, seconds=6)], [a]).parts[0].start == 3.0


@needs_ffmpeg
def test_a_long_clip_with_one_key_frame_cannot_be_cut_late(tmp_path):
    a = _clip(tmp_path / "a.mp4", seconds=6, gop=1000)
    with pytest.raises(VideoFailure) as exc:
        edit.cut(a, _part(start=4, seconds=6), str(tmp_path / "late.mp4"))
    assert exc.value.code == "edit_cut_not_possible"
    piece, _ = edit.cut(a, _part(end=3, seconds=6), str(tmp_path / "early.mp4"))  # its end cuts anywhere
    assert abs(edit.seconds_of(piece) - 3.0) < 0.15 and _clean(piece)


@needs_ffmpeg
def test_clips_of_another_size_or_sound_are_refused_as_a_copy_would_break(tmp_path):
    a = _clip(tmp_path / "a.mp4")
    assert edit.differs([edit.probe(a), edit.probe(_clip(tmp_path / "wide.mp4", size="640x360"))]) == "size"
    assert edit.differs([edit.probe(a), edit.probe(_clip(tmp_path / "hz.mp4", hz=32000))]) == "sound"
    rate = _clip(tmp_path / "rate.mp4", rate=30)
    assert edit.differs([edit.probe(a), edit.probe(rate)]) is None  # another frame rate copies fine
    out = str(tmp_path / "rates.mp4")
    edit.concat([a, rate], out, str(tmp_path))
    assert _clean(out)


@needs_ffmpeg
def test_another_h264_profile_of_the_same_size_copies_clean(tmp_path):
    high, main = _clip(tmp_path / "high.mp4"), _clip(tmp_path / "main.mp4", profile="main")
    assert edit.differs([edit.probe(high), edit.probe(main)]) is None
    out = str(tmp_path / "profiles.mp4")
    edit.concat([high, main], out, str(tmp_path))
    assert _clean(out)


@needs_ffmpeg
def test_a_silent_clip_among_clips_with_sound_gets_a_silent_track(tmp_path):
    loud, quiet = _clip(tmp_path / "loud.mp4"), _clip(tmp_path / "quiet.mp4", sound=False)
    facts = [edit.probe(loud), edit.probe(quiet), edit.probe(loud)]
    paths, facts = edit.give_silent_clips_sound([loud, quiet, loud], facts, str(tmp_path))
    assert facts[1].audio == facts[0].audio and facts[1].video == edit.probe(quiet).video
    out = str(tmp_path / "joined.mp4")
    edit.concat(paths, out, str(tmp_path))
    assert abs(edit.seconds_of(out) - 12.0) < 0.3 and _clean(out)


@needs_ffmpeg
def test_a_file_that_is_no_video_fails(tmp_path):
    junk = tmp_path / "junk.mp4"
    junk.write_bytes(b"not a video")
    with pytest.raises(VideoFailure) as exc:
        edit.probe(str(junk))
    assert exc.value.code == "edit_failed"


# --------------------------------------------------------------------------- a sound track over the edit


def _audio(path, *, seconds=3, tone=660, codec="libmp3lame"):
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={tone}:duration={seconds}",
                    "-c:a", codec, "-y", str(path)], check=True)
    return str(path)


def _track(at=0.0, start=0.0, mode="replace", seconds=3.0):
    return edit.Track(references.VideoRef("library", uuid.UUID(B), seconds), at, start, mode)


def _loudness(path, start, end) -> float:
    """The mean volume (dB) of the file's sound between two seconds."""
    out = subprocess.run(["ffmpeg", "-v", "info", "-ss", str(start), "-t", str(end - start), "-i", path, "-vn",
                          "-af", "volumedetect", "-f", "null", "-"], capture_output=True, text=True)
    line = next(l for l in out.stderr.splitlines() if "mean_volume" in l)
    return float(line.split("mean_volume:")[1].split("dB")[0])


def test_a_track_round_trips_and_names_its_kind():
    track = _track(at=1.5, start=2, mode="under")
    back = edit.stored_track([track.as_json()])
    assert (back.ref.id, back.at, back.start, back.mode, back.ref.seconds) == (track.ref.id, 1.5, 2.0, "under", 3.0)
    assert edit.stored_track(None) is None
    assert edit.kind_of([_part()], track) == "sound"
    assert edit.kind_of([_part(), _part(B)], track) == "join"


def test_a_malformed_track_is_refused():
    for item, code in (({"kind": "library", "id": "x"}, "reference_unavailable"),
                       ({"kind": "chat_video", "id": B}, "reference_unavailable"),
                       ({"kind": "library", "id": B, "mode": "loud"}, "edit_audio_mode"),
                       ({"kind": "library", "id": B, "at": -1}, "edit_range_invalid")):
        with pytest.raises(HTTPException) as caught:
            edit.parse_track(item)
        assert caught.value.detail["code"] == code
    assert edit.parse_track(None) is None


def test_one_whole_video_with_a_track_is_an_edit(monkeypatch):
    _lengths(monkeypatch)
    with pytest.raises(HTTPException) as caught:
        edit.checked(None, uuid.uuid4(), [{"kind": "library", "id": A}])
    assert caught.value.detail["code"] == "edit_nothing"
    assert len(edit.checked(None, uuid.uuid4(), [{"kind": "library", "id": A}], with_track=True)) == 1


def test_a_track_starts_inside_the_video_and_inside_the_audio(monkeypatch):
    seen = {}

    def validate(db, user_id, refs, media="video", *, any_format=False):
        seen.update(media=media, any_format=any_format)
        return [references.VideoRef(r.kind, r.id, 10.0) for r in refs]

    monkeypatch.setattr(references, "validate", validate)
    track = edit.checked_track(None, uuid.uuid4(), {"kind": "library", "id": B, "at": 2, "start": 4}, 6.0)
    assert (track.at, track.start, track.ref.seconds) == (2.0, 4.0, 10.0)
    assert seen == {"media": "audio", "any_format": True}  # any audio: ffmpeg reads M4A and OGG too
    for item in ({"kind": "library", "id": B, "at": 6}, {"kind": "library", "id": B, "start": 10}):
        with pytest.raises(HTTPException) as caught:
            edit.checked_track(None, uuid.uuid4(), item, 6.0)
        assert caught.value.detail["code"] == "edit_audio_range"


@needs_ffmpeg
def test_a_track_replaces_the_sound_and_the_picture_is_copied(tmp_path):
    video = _clip(tmp_path / "v.mp4", seconds=4)
    music = _audio(tmp_path / "m.mp3", seconds=8)
    out = str(tmp_path / "out.mp4")
    edit.lay_track(video, music, _track(seconds=8), out)
    assert _clean(out)
    assert edit.probe(out).video == edit.probe(video).video  # the picture copied, never re-encoded
    assert edit.probe(out).audio[0] == "aac"
    assert abs(edit.seconds_of(out) - 4.0) < 0.2  # a longer track is cut at the video's end


@needs_ffmpeg
def test_a_short_track_laid_late_leaves_silence_around_it(tmp_path):
    video = _clip(tmp_path / "v.mp4", seconds=6)
    voice = _audio(tmp_path / "voice.m4a", seconds=2, codec="aac")
    out = str(tmp_path / "out.mp4")
    edit.lay_track(video, voice, _track(at=2, seconds=2), out)
    assert _clean(out) and abs(edit.seconds_of(out) - 6.0) < 0.2
    assert _loudness(out, 0.2, 1.8) < -80 and _loudness(out, 2.2, 3.8) > -40 and _loudness(out, 4.3, 5.8) < -80


@needs_ffmpeg
def test_under_and_over_keep_both_sounds_at_their_levels(tmp_path):
    video = _clip(tmp_path / "v.mp4", seconds=4)
    music = _audio(tmp_path / "m.mp3", seconds=4)
    under, over = str(tmp_path / "under.mp4"), str(tmp_path / "over.mp4")
    edit.lay_track(video, music, _track(mode="under", seconds=4), under)
    edit.lay_track(video, music, _track(mode="over", seconds=4), over)
    assert _clean(under) and _clean(over)
    replaced = str(tmp_path / "replaced.mp4")
    edit.lay_track(video, music, _track(seconds=4), replaced)
    # both play in each; neither is the track alone
    assert _loudness(under, 0.5, 3.5) != _loudness(replaced, 0.5, 3.5)
    assert _loudness(over, 0.5, 3.5) != _loudness(replaced, 0.5, 3.5)


@needs_ffmpeg
def test_a_silent_clip_takes_the_track_as_its_sound(tmp_path):
    video = _clip(tmp_path / "v.mp4", seconds=3, sound=False)
    music = _audio(tmp_path / "m.mp3", seconds=3)
    out = str(tmp_path / "out.mp4")
    edit.lay_track(video, music, _track(mode="under", start=1, seconds=3), out)
    assert _clean(out) and edit.probe(out).audio is not None and abs(edit.seconds_of(out) - 3.0) < 0.2


PLAYLIST = "#EXTM3U\n#EXT-X-TARGETDURATION:4\n#EXTINF:4,\n{}\n#EXT-X-ENDLIST\n"


@needs_ffmpeg
def test_a_playlist_uploaded_as_a_video_or_a_sound_is_never_opened(tmp_path):
    """Left to guess, ffmpeg reads a playlist's entries: here a real clip beside it, on a server any address."""
    clip = _clip(tmp_path / "clip.mp4")
    fake = tmp_path / "fake.mp4"
    fake.write_text(PLAYLIST.format("clip.mp4"))
    with pytest.raises(VideoFailure) as exc:
        edit.probe(str(fake))
    assert exc.value.code == "edit_failed"
    edit.concat([clip, str(fake)], str(tmp_path / "out.mp4"), str(tmp_path))
    assert edit.seconds_of(str(tmp_path / "out.mp4")) < 5  # the playlist's clip would have made it 8
    track = edit.Track(references.VideoRef("library", uuid.UUID(A), 4.0))
    with pytest.raises(VideoFailure):
        edit.lay_track(clip, str(fake), track, str(tmp_path / "sound.mp4"))
