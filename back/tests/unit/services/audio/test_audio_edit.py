"""Editing audio: ``services/audio/edit`` on real files — trim, cut out, join, loop, fade — and
the sound track it prepares for a video."""

from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

from app.services import ffmpeg
from app.services.audio import edit
from app.services.videos import edit as video_edit
from app.services.videos import references

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="ffmpeg is not in this image")
A = "00000000-0000-0000-0000-00000000000a"
B = "00000000-0000-0000-0000-00000000000b"


def _tones(path, *tones, seconds=2, hz=44100, channels=2, codec=()):
    """``seconds`` of each tone, one after another: which part of the file a cut holds is heard by its pitch."""
    inputs, pads = [], ""
    for n, tone in enumerate(tones):
        inputs += ["-f", "lavfi", "-i", f"sine=frequency={tone}:duration={seconds}:sample_rate={hz}"]
        pads += f"[{n}:a]"
    subprocess.run(["ffmpeg", "-v", "error", *inputs, "-filter_complex", f"{pads}concat=n={len(tones)}:v=0:a=1[a]",
                    "-map", "[a]", "-ac", str(channels), *codec, "-y", str(path)], check=True)
    return str(path)


def _pitch(path, at) -> int:
    """The tone heard around second ``at``, by its zero crossings."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-af", f"atrim={at}:{at + 0.2}", "-ac", "1", "-ar",
                          "44100", "-f", "s16le", "-"], capture_output=True, check=True).stdout
    samples = memoryview(raw).cast("h")
    crossings = sum(1 for a, b in zip(samples, samples[1:]) if (a < 0) != (b < 0))
    return round(crossings / 2 / (len(samples) / 44100) / 50) * 50


def _level(path, start, end) -> float:
    out = subprocess.run(["ffmpeg", "-i", path, "-af", f"atrim={start}:{end},volumedetect", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    return float(out.split("mean_volume:")[1].split("dB")[0])


def _item(ref_id=A, start=None, end=None):
    return {"kind": "library", "id": ref_id, "start": start, "end": end}


def _made(tmp_path, paths, items, **how):
    work = tmp_path / uuid.uuid4().hex
    work.mkdir()
    return edit.make([str(p) for p in paths], edit.plan_of(items, **how), str(work))


def _refused(call) -> str:
    with pytest.raises(edit.AudioRefused) as caught:
        call()
    return caught.value.code


def test_keeping_a_range_and_cutting_it_out_are_two_results(tmp_path):
    song = _tones(tmp_path / "song.mp3", 300, 600, 900)  # 0-2, 2-4, 4-6
    kept, seconds = _made(tmp_path, [song], [_item(start=2, end=4)])
    assert abs(seconds - 2) < 0.05 and abs(edit.seconds_of(kept) - 2) < 0.06
    assert _pitch(kept, 0.1) == 600 and _pitch(kept, 1.7) == 600
    rest, seconds = _made(tmp_path, [song, song], [_item(end=2), _item(start=4)])
    assert abs(seconds - 4) < 0.1
    assert _pitch(rest, 1.7) == 300 and _pitch(rest, 2.1) == 900


def test_unlike_files_join(tmp_path):
    first = _tones(tmp_path / "a.mp3", 300)
    second = _tones(tmp_path / "b.wav", 600, hz=22050, channels=1)
    third = _tones(tmp_path / "c.m4a", 900, hz=48000, codec=("-c:a", "aac"))
    fourth = _tones(tmp_path / "d.ogg", 1200, hz=48000, codec=("-c:a", "libopus"))
    out, seconds = _made(tmp_path, [first, second, third, fourth], [_item(), _item(B), _item(), _item(B)])
    assert abs(seconds - 8) < 0.15 and abs(edit.seconds_of(out) - seconds) < 0.06
    assert [_pitch(out, t) for t in (1, 3, 5, 7)] == [300, 600, 900, 1200]
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,sample_rate,channels", "-of",
                            "csv=p=0", out], capture_output=True, text=True).stdout.strip()
    assert probe == "mp3,44100,2"


def test_ten_seconds_become_thirty_and_fade(tmp_path):
    song = _tones(tmp_path / "song.mp3", 300, 600, seconds=5)
    out, seconds = _made(tmp_path, [song], [_item()], length=30, fade_out=3)
    assert seconds == 30 and abs(edit.seconds_of(out) - 30) < 0.05
    assert [_pitch(out, t) for t in (2, 7, 12, 17, 22)] == [300, 600, 300, 600, 300]
    assert _level(out, 29.5, 30) < _level(out, 20, 25) - 12
    short, seconds = _made(tmp_path, [song], [_item()], length=3)
    assert seconds == 3 and abs(edit.seconds_of(short) - 3) < 0.05


def test_the_same_edit_writes_the_same_bytes(tmp_path):
    song = _tones(tmp_path / "song.mp3", 300, 600)
    first, _ = _made(tmp_path, [song], [_item(start=1)], length=9, fade_in=1)
    again, _ = _made(tmp_path, [song], [_item(start=1)], length=9, fade_in=1)
    assert Path(first).read_bytes() == Path(again).read_bytes()


def test_what_the_files_do_not_hold_is_refused(tmp_path):
    song = _tones(tmp_path / "song.mp3", 300)
    assert _refused(lambda: _made(tmp_path, [song], [_item(start=5, end=6)])) == "audio_range_invalid"
    out, seconds = _made(tmp_path, [song], [_item(start=1, end=2.6)])  # a length said roundly: its end
    assert abs(seconds - 1) < 0.06
    assert _refused(lambda: _made(tmp_path, [song], [_item(start=1, end=60)])) == "audio_range_invalid"
    for name, body in (("broken.mp3", b"\x00\x01nonsense" * 400), ("list.mp3", f"#EXTM3U\n#EXTINF:2,\n{song}\n".encode())):
        (tmp_path / name).write_bytes(body)
        with pytest.raises(ffmpeg.FfmpegFailed) as failed:
            _made(tmp_path, [tmp_path / name], [_item(end=1)])
        assert failed.value.code == "refused"


def test_numbers_are_checked_before_any_file_is_read():
    assert _refused(lambda: edit.plan_of([])) == "audio_edit_nothing"
    assert _refused(lambda: edit.plan_of([_item()] * 21)) == "audio_edit_too_many"
    assert _refused(lambda: edit.plan_of([_item(start=3, end=2)])) == "audio_range_invalid"
    assert _refused(lambda: edit.plan_of([_item(start=-1)])) == "audio_range_invalid"
    assert _refused(lambda: edit.plan_of([_item()], length=601)) == "audio_too_long"
    assert _refused(lambda: edit.plan_of([{"kind": "chat_video", "id": A}])) == "reference_unavailable"
    assert edit.plan_of([_item()]).untouched and not edit.plan_of([_item()], fade_out=1).untouched


def test_a_third_edit_at_once_is_told_to_wait(monkeypatch):
    monkeypatch.setattr(edit, "SLOT_WAIT_S", 0)
    with edit._slot(), edit._slot():
        def third():
            with edit._slot():
                pass
        assert _refused(third) == "audio_edit_busy"
    with edit._slot():
        pass


def test_an_edit_is_named_once():
    assert edit.file_name("My song.wav") == "My song edited.mp3" == edit.file_name("My song edited.mp3")
    assert edit.file_name("") == "Audio edited.mp3"


def _video(path, seconds):
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc=size=160x90:rate=10:duration={seconds}",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-y", str(path)], check=True)
    return str(path)


def _laid(tmp_path, video, song, **how):
    track = video_edit.parse_track({"kind": "library", "id": A, **how})
    track = video_edit.stored_track([track.as_json()])  # as the worker reads it
    audio, left = video_edit._prepared(video, song, track, str(tmp_path))
    out = str(tmp_path / "laid.mp4")
    video_edit.lay_track(video, audio, left, out)
    return out


def test_a_track_range_repeats_to_the_videos_end_and_fades(tmp_path):
    video, song = _video(tmp_path / "v.mp4", 12), _tones(tmp_path / "song.mp3", 300, 600, 900)
    out = _laid(tmp_path, video, song, at=1, start=2, end=6, loop=True, fade_out=2)
    assert abs(video_edit.seconds_of(out, picture=True) - 12) < 0.2
    assert _level(out, 0, 0.9) < -80
    assert [_pitch(out, t) for t in (2, 4, 6, 8)] == [600, 900, 600, 900]  # 2-6 s of the song, over and over, from 1 s
    assert _level(out, 11.5, 12) < _level(out, 6, 8) - 12


def test_a_track_that_does_not_repeat_fades_where_it_ends(tmp_path):
    video, song = _video(tmp_path / "v.mp4", 8), _tones(tmp_path / "song.mp3", 300, 600)
    out = _laid(tmp_path, video, song, end=3, fade_out=1)
    assert _level(out, 2.7, 3) < _level(out, 0.5, 1.5) - 8 and _level(out, 3.3, 8) < -80


def test_a_track_row_written_before_still_lays_the_file_itself():
    track = video_edit.stored_track([{"kind": "library", "id": A, "seconds": 900.0, "at": 2, "start": 4, "mode": "under"}])
    assert track.plain and video_edit._prepared("video", "song", track, "nowhere") == ("song", track)
    assert video_edit.parse_track({"kind": "library", "id": A, "loop": True}).as_json()["loop"] is True


def test_an_audio_just_sent_is_measured_not_refused(monkeypatch):
    from app.services import media_audio

    source = references.Source("key", None, "audio", "audio/mp4", "voice.m4a")
    monkeypatch.setattr(references, "_source", lambda *a: source)
    monkeypatch.setattr(media_audio, "store_audio_facts", lambda db, kind, row_id: 7.5 if kind == "asset" else None)
    ref = references.VideoRef("library", uuid.UUID(A))
    assert references.validate(None, "u", [ref], media="audio", any_format=True)[0].seconds == 7.5


def test_the_working_files_stay_in_the_workdir(tmp_path):
    song = _tones(tmp_path / "song.mp3", 300)
    before = set(os.listdir(tmp_path))
    _made(tmp_path, [song], [_item()], length=5)
    assert len(set(os.listdir(tmp_path)) - before) == 1
