"""Audio files: the kind and its cap, the download sniff, the
networks' audio rule (judged once per part), a draft with no account, the
length read, and the two publishers that take audio — Telegram's ``sendAudio``
and Mastodon's processed upload — over their HTTP boundaries."""

from __future__ import annotations

import io
import json
import struct
import uuid
import wave
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi import HTTPException

from app.mcp.errors import McpFailure
from app.services.media_types import ALLOWED_AUDIO_TYPES, MAX_AUDIO_SIZE, classify_media_type
from tests.support.fakes.redis import fake_redis  # noqa: F401 (fixture)

pytestmark = pytest.mark.unit

MB = 1024 * 1024


# --------------------------------------------------------------------------- #
# Real tiny samples, built here
# --------------------------------------------------------------------------- #
def wav_bytes(seconds: float = 2.0, rate: int = 8000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(b"\x00\x00" * int(seconds * rate))
    return buf.getvalue()


def mp3_bytes(frames: int = 40, *, id3: bool = False) -> bytes:
    """MPEG-1 Layer III frames, 128 kbps, 44.1 kHz (417 bytes each, silent)."""
    frame = bytes([0xFF, 0xFB, 0x90, 0x64]) + b"\x00" * 413
    tag = b"ID3\x03\x00\x00\x00\x00\x00\x00" if id3 else b""
    return tag + frame * frames


def m4a_head(brand: bytes = b"M4A ") -> bytes:
    return struct.pack(">I", 24) + b"ftyp" + brand + b"\x00\x00\x00\x00" + b"isom" + b"mp42" + b"\x00" * 40


def ogg_head() -> bytes:
    return b"OggS\x00\x02" + b"\x00" * 22 + b"\x01vorbis" + b"\x00" * 40


def _audio(mime="audio/mpeg", size=1000, name="song.mp3", seconds=None):
    return SimpleNamespace(media_type="audio", mime_type=mime, file_size=size, file_name=name,
                           duration_seconds=seconds)


def _image(mime="image/png"):
    return SimpleNamespace(media_type="image", mime_type=mime, file_size=1000)


# --------------------------------------------------------------------------- #
# The kind and its cap
# --------------------------------------------------------------------------- #
def test_every_audio_type_classifies_as_audio_and_others_are_refused():
    assert {classify_media_type(mime) for mime in ALLOWED_AUDIO_TYPES} == {"audio"}
    assert classify_media_type("image/png") == "image" and classify_media_type("video/mp4") == "video"
    with pytest.raises(HTTPException) as refused:
        classify_media_type("audio/flac")
    assert refused.value.status_code == 422 and refused.value.detail == "Unsupported file type: audio/flac"


def test_audio_has_one_50_mb_cap_on_every_plan():
    from app.services import media

    user = SimpleNamespace(id=uuid.uuid4(), plan="free", plan_source="system", is_admin=False)
    assert MAX_AUDIO_SIZE == 50 * MB
    assert media.validate_upload_file(user, "audio/mpeg", MAX_AUDIO_SIZE) == "audio"
    with pytest.raises(HTTPException) as refused:
        media.validate_upload_file(user, "audio/wav", MAX_AUDIO_SIZE + 1)
    assert refused.value.status_code == 413
    assert refused.value.detail == "File too large. Max 50MB for audio"


def test_a_confirm_past_the_declared_size_is_held_to_the_audio_cap(monkeypatch):
    from app.services import media

    monkeypatch.setattr(media, "delete_object", lambda key: None)
    row = SimpleNamespace(id=uuid.uuid4(), r2_key="k", file_size=10, media_type="audio", user_id=uuid.uuid4())
    with pytest.raises(HTTPException) as refused:
        media._enforce_real_object_size(MagicMock(), row, MAX_AUDIO_SIZE + 1)
    assert refused.value.status_code == 413 and refused.value.detail.endswith("for audio")


# --------------------------------------------------------------------------- #
# The sniff
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("data, mime, ext", [
    (mp3_bytes(), "audio/mpeg", "mp3"),
    (mp3_bytes(id3=True), "audio/mpeg", "mp3"),
    (m4a_head(), "audio/mp4", "m4a"),
    (m4a_head(b"M4B "), "audio/mp4", "m4a"),
    (wav_bytes(), "audio/wav", "wav"),
    (ogg_head(), "audio/ogg", "ogg"),
])
def test_each_audio_format_sniffs_as_audio(data, mime, ext):
    from app.mcp.media_bodies import audio_mime, sniff_format

    assert sniff_format(data[:64]) == "AUDIO"
    assert audio_mime(data[:64]) == (mime, ext)


def test_video_and_image_bytes_keep_their_kind():
    from app.mcp.media_bodies import sniff_format

    assert sniff_format(m4a_head(b"isom")) == "VIDEO"
    assert sniff_format(m4a_head(b"M4V ")) == "VIDEO"
    assert sniff_format(b"\xff\xd8\xff\xe0" + b"\x00" * 60) == "JPEG"
    assert sniff_format(b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 50) == "WEBP"
    assert sniff_format(bytes([0xFF, 0xF1, 0x50, 0x80]) + b"\x00" * 60) is None  # AAC ADTS, not Layer III


def test_a_downloaded_audio_is_spooled_with_its_length():
    from app.mcp.media_bodies import spool_audio

    data = wav_bytes(seconds=2.0)
    fetched = spool_audio(data[:64], iter([data[64:]]), MAX_AUDIO_SIZE)
    try:
        assert fetched.media_type == "audio" and (fetched.mime, fetched.ext) == ("audio/wav", "wav")
        assert fetched.size == len(data) and fetched.duration_seconds == pytest.approx(2.0)
        assert fetched.file.read() == data
    finally:
        fetched.close()


def test_an_audio_over_the_cap_is_refused_as_audio():
    from app.mcp.media_bodies import MediaTooLarge, spool_audio

    data = mp3_bytes(frames=10)
    with pytest.raises(MediaTooLarge) as refused:
        spool_audio(data[:64], iter([data[64:]]), 1000)
    assert refused.value.kind == "audio" and "audio file is larger" in refused.value.message


def test_a_fetch_that_takes_no_audio_refuses_it_after_the_sniff(monkeypatch):
    """``fetch_media`` with no audio cap (a chat photo, a post's media view): the
    caller's ``admit`` speaks first, else ``unsupported_media_type``."""
    from app.mcp import media_fetch
    from app.mcp.tools_post_media import _image_only

    data = mp3_bytes()

    class Stream:
        response = httpx.Response(200, headers={"content-type": "audio/mpeg"})

        def iter_bytes(self):
            return iter([data])

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(media_fetch, "safe_stream_sync", lambda *a, **k: Stream())
    with pytest.raises(McpFailure) as refused:
        media_fetch.fetch_media("https://cdn.example.com/a.mp3", video_max_bytes=0)
    assert refused.value.code == "unsupported_media_type"
    with pytest.raises(McpFailure) as refused:
        media_fetch.fetch_media("https://cdn.example.com/a.mp3", video_max_bytes=0, admit=_image_only)
    assert "audio file" in refused.value.message
    fetched = media_fetch.fetch_media("https://cdn.example.com/a.mp3", video_max_bytes=0, audio_max_bytes=MB)
    try:
        assert fetched.media_type == "audio" and fetched.mime == "audio/mpeg"
        assert fetched.duration_seconds == pytest.approx(1.045, abs=0.01)
    finally:
        fetched.close()


def test_audio_responses_are_not_refused_from_their_headers():
    from app.mcp.media_fetch import reject_non_media

    for mime in ("audio/mpeg", "audio/ogg", "audio/wav", "audio/mp4"):
        reject_non_media(httpx.Response(200, headers={"content-type": mime}))


# --------------------------------------------------------------------------- #
# The networks' rule
# --------------------------------------------------------------------------- #
def test_the_registry_says_who_takes_audio():
    from app.services.networks.registry import PROVIDERS, audio_platforms, describe

    assert audio_platforms() == ("mastodon", "telegram")
    mastodon, telegram, x = describe("mastodon")["media"], describe("telegram")["media"], describe("x")["media"]
    assert (mastodon["max_audios"], mastodon["audio_mimes"], mastodon["max_audio_bytes"]) == (1, None, 50 * MB)
    assert telegram["max_audios"] == 1 and telegram["max_audio_bytes"] == 50 * MB
    assert telegram["audio_mimes"] == ["audio/m4a", "audio/mp3", "audio/mp4", "audio/mpeg", "audio/x-m4a"]
    assert (x["max_audios"], x["audio_mimes"], x["max_audio_bytes"]) == (0, None, None)
    for name in PROVIDERS:
        kinds = {kind for post_type in describe(name)["post_types"] for kind in post_type["media_kinds"]}
        assert ("audio" in kinds) == (name in ("mastodon", "telegram")), name


def test_the_audio_rule_codes_and_words():
    from app.services.publish_media_networks import file_limit_issues

    def codes(platform, items):
        return [(i.code, i.message, i.fields["platform"]) for i in file_limit_issues(platform, items, "media")]

    assert codes("x", [_audio()]) == [
        ("audio_not_supported", "X does not take audio files. Audio goes to: Mastodon, Telegram.", "x")]
    assert codes("mastodon", [_audio(), _image()]) == [
        ("audio_not_alone", "Mastodon takes an audio file alone in its post.", "mastodon")]
    assert codes("mastodon", [_audio(), _audio()]) == [
        ("too_many_audio", "Mastodon takes 1 audio file a post.", "mastodon")]
    assert codes("telegram", [_audio("audio/wav", name="a.wav")]) == [
        ("unsupported_audio_type", "Telegram takes MP3 or M4A audio.", "telegram")]
    assert codes("telegram", [_audio("audio/ogg")])[0][0] == "unsupported_audio_type"
    assert codes("telegram", [_audio(size=50 * MB + 1)]) == [
        ("audio_too_large", "Telegram accepts audio files up to 50 MB.", "telegram")]
    assert codes("mastodon", [_audio("audio/ogg")]) == codes("telegram", [_audio("audio/x-m4a")]) == []


def test_the_providers_collectors_treat_audio_as_alone():
    from app.services.networks.mastodon import PROVIDER as MASTODON
    from app.services.networks.x import PROVIDER as X
    from app.services.telegram_channels.rules import collect_telegram_media_issues

    assert [i.code for i in MASTODON.part_media_issues([_audio(), _image()], "", field="media")] == ["mixed_media"]
    assert MASTODON.part_media_issues([_audio()], "", field="media") == []
    assert [i.code for i in collect_telegram_media_issues([_audio(), _image()])] == ["audio_not_alone"]
    assert collect_telegram_media_issues([_audio()]) == []
    # The default collector never counts an audio as a photo.
    from app.services.networks.validation import NetworkValidation

    assert NetworkValidation.part_media_issues(X, [_audio()] + [_image("image/jpeg")] * 20, "", field="m") == []


def test_a_part_holding_audio_judges_the_file_by_its_sniffed_kind():
    """A second audio by URL onto a Mastodon part holding one answered
    audio_not_alone, judged on an image stand-in before the sniff."""
    from app.services.posts.media_url_rules import _Candidate, _check_x_rule, _refuse_if_part_full

    held = [_audio()]
    _refuse_if_part_full(held, "", 1, "mastodon")  # the sniff decides, not a stand-in

    def refused(candidate):
        with pytest.raises(McpFailure) as raised:
            _check_x_rule([*held, candidate], "", 1, "mastodon")  # admit, after the sniff
        return [issue["code"] for issue in raised.value.to_dict()["issues"]]

    assert refused(_Candidate("audio", "audio/mpeg")) == ["too_many_audio"]
    assert refused(_Candidate("image", "image/png")) == ["audio_not_alone"]
    with pytest.raises(McpFailure) as full:  # a part full of images is still refused before any fetch
        _refuse_if_part_full([_image()] * 20, "", 1, "x")
    assert full.value.to_dict()["issues"][0]["code"]


def test_a_draft_with_no_account_takes_audio_and_keeps_x_rules_for_the_rest():
    from app.services.posts.media_url_rules import MediaTarget, _check_x_rule, _refuse_if_part_full

    accountless = [MediaTarget("x", "X", accountless=True)]
    _check_x_rule([_audio()], "", 1, accountless)
    _refuse_if_part_full([_audio()], "", 1, accountless)
    with pytest.raises(McpFailure) as refused:
        _check_x_rule([_image()] * 21, "", 1, accountless)  # X's 20 images still hold
    assert refused.value.to_dict()["issues"][0]["code"] == "too_many_images"
    with pytest.raises(McpFailure) as refused:
        _check_x_rule([_audio()], "", 1, [MediaTarget("x", "X")])
    body = refused.value.to_dict()
    assert body["issues"][0]["code"] == "audio_not_supported" and body["hint_id"] == "media_file_unfit"


def test_the_send_time_guard_refuses_audio_a_network_does_not_take():
    from app.services import publish_failure_codes as failure_codes
    from app.services.publish_media_networks import require_sendable_audio

    db = MagicMock()
    db.query.return_value.filter.return_value.filter.return_value.all.return_value = [_audio("audio/wav")]
    with pytest.raises(HTTPException) as refused:
        require_sendable_audio(db, platform="telegram", user_id=uuid.uuid4(), post_id=None, media_ids=[uuid.uuid4()])
    assert refused.value.code == "unsupported_audio_type"
    assert refused.value.failure_code == failure_codes.CLIENT_ERROR
    require_sendable_audio(db, platform="mastodon", user_id=uuid.uuid4(), post_id=None, media_ids=[uuid.uuid4()])
    require_sendable_audio(db, platform="x", user_id=uuid.uuid4(), post_id=None, media_ids=[])  # text only


# --------------------------------------------------------------------------- #
# The length
# --------------------------------------------------------------------------- #
def test_the_length_is_read_from_real_bytes_and_never_raises():
    from app.services.media_audio import read_audio_facts

    assert read_audio_facts(io.BytesIO(wav_bytes(seconds=3.0))) == pytest.approx(3.0)
    assert read_audio_facts(io.BytesIO(mp3_bytes(frames=40))) == pytest.approx(1.045, abs=0.01)
    assert read_audio_facts(io.BytesIO(b"not audio at all" * 10)) is None


# --------------------------------------------------------------------------- #
# Telegram: sendAudio
# --------------------------------------------------------------------------- #
@pytest.fixture()
def telegram_part(fake_redis, monkeypatch):  # noqa: F811
    from app.services.connectors import instagram_publish
    from app.services.publish import media_selection
    from app.services.telegram_channels import api, publish

    connection = SimpleNamespace(id=uuid.uuid4(), platform_user_id="-1001234", platform_username="news",
                                 token_status="valid")
    monkeypatch.setattr(api, "configured", lambda: True)
    monkeypatch.setattr(publish, "_connection", lambda db, user_id, connection_id: connection)
    monkeypatch.setattr(instagram_publish, "part_in_flight", lambda db, cid, post_id=None: ("sp:9#0", frozenset()))
    monkeypatch.setattr("app.services.r2_storage.download_fileobj", lambda key, handle: handle.write(b"ID3audio"))
    media: list = []
    monkeypatch.setattr(media_selection, "load_publish_media", lambda *a, **k: media)
    sends: list = []

    async def call(method, *, json=None, data=None, files=None, **kwargs):
        sends.append((method, data or json, {k: v[0] for k, v in (files or {}).items()}))
        return api.Reply(status=200, ok=True, result={"message_id": 77})

    monkeypatch.setattr(api, "call", call)
    return publish, media, sends


async def _telegram(publish, text="Listen"):
    return await publish.publish_to_telegram(
        MagicMock(), user_id=uuid.uuid4(), connection_id=uuid.uuid4(), text=text, post_id=None,
        delivery_post_id="d1", reply_to=None, media_ids=None,
    )


async def test_telegram_sends_an_mp3_by_send_audio_with_its_title_and_length(telegram_part):
    from app.services.publish.media_selection import PublishMedia

    publish, media, sends = telegram_part
    media.append(PublishMedia(uuid.uuid4(), "k", "audio", "audio/mpeg", 8, None, "Morning show.mp3", 42.6))
    result = await _telegram(publish)
    assert result["post_id"] == "77c"
    method, form, files = sends[0]
    assert method == "sendAudio" and files == {"audio": "Morning show.mp3"}
    assert (form["title"], form["duration"], form["caption"]) == ("Morning show", "43", "Listen")


async def test_telegram_refuses_audio_with_anything_else(telegram_part):
    from app.services.publish.media_selection import PublishMedia

    publish, media, sends = telegram_part
    media.extend([PublishMedia(uuid.uuid4(), "k", "audio", "audio/mpeg", 8, None, "a.mp3"),
                  PublishMedia(uuid.uuid4(), "p", "image", "image/png", 8)])
    with pytest.raises(HTTPException) as refused:
        await _telegram(publish)
    assert refused.value.status_code == 400 and not sends


def test_telegram_refuses_ogg_and_wav_before_schedule():
    from app.services.networks.telegram import PROVIDER
    from app.services.publish_media_networks import file_limit_issues

    for mime in ("audio/ogg", "audio/opus", "audio/wav", "audio/x-wav"):
        assert [i.code for i in file_limit_issues(PROVIDER.platform, [_audio(mime)], "media")] == [
            "unsupported_audio_type"], mime


# --------------------------------------------------------------------------- #
# Mastodon: the upload waits on its processing
# --------------------------------------------------------------------------- #
async def test_mastodon_uploads_an_audio_and_waits_for_its_processing(monkeypatch):
    import app.services.connectors.instagram_publish as instagram_publish
    import app.services.publish.media_selection as media_selection
    import app.services.r2_storage as r2_storage
    from app.services.mastodon import instance, publish
    from app.services.publish.media_selection import PublishMedia

    host = "example-mastodon.social"
    connection = SimpleNamespace(id=uuid.uuid4(), access_token="tok", token_status="valid", platform="mastodon",
                                 platform_user_id=f"1@{host}", platform_auth_meta=json.dumps({"instance": host}))
    item = PublishMedia(uuid.uuid4(), "k", "audio", "audio/mpeg", 8, None, "talk.mp3", 61.0)
    monkeypatch.setattr(publish, "_connection", lambda *a: connection)
    monkeypatch.setattr(instagram_publish, "part_in_flight", lambda db, cid, post_id=None: ("sp:a#0", None))
    monkeypatch.setattr(media_selection, "load_publish_media", lambda *a, **kw: [item])
    monkeypatch.setattr(r2_storage, "generate_presigned_get_url", lambda key: "https://r2.example/k")
    monkeypatch.setattr(publish, "_recall", lambda key: {})
    monkeypatch.setattr(publish, "_remember", lambda key, uploaded: None)

    async def no_sleep(_s):
        return None

    async def download(url):
        return b"ID3audio"

    monkeypatch.setattr(publish.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(publish, "_download", download)
    calls: list[httpx.Request] = []
    checks = iter([httpx.Response(206, json={}), httpx.Response(200, json={"url": "https://f/a.mp3"})])

    def handle(request):
        calls.append(request)
        if request.url.path == "/api/v2/media":
            return httpx.Response(202, json={"id": "a1"})
        if request.url.path == "/api/v1/media/a1":
            return next(checks)
        return httpx.Response(200, json={"id": "9", "url": "p"})

    async def transport(_host):
        return httpx.MockTransport(handle)

    monkeypatch.setattr(instance, "_transport", transport)
    await publish.publish_to_mastodon(
        MagicMock(), user_id=uuid.uuid4(), connection_id=uuid.uuid4(), text="", post_id=uuid.uuid4(),
        delivery_post_id=uuid.uuid4(), reply_to=None, media_ids=None, visibility="public", spoiler_text=None,
    )
    assert [r.url.path for r in calls] == ["/api/v2/media", "/api/v1/media/a1", "/api/v1/media/a1", "/api/v1/statuses"]
    assert b"audio/mpeg" in calls[0].content
    assert json.loads(calls[-1].content)["media_ids"] == ["a1"]


async def test_mastodon_refuses_audio_beside_a_photo_at_send(monkeypatch):
    import app.services.connectors.instagram_publish as instagram_publish
    import app.services.publish.media_selection as media_selection
    from app.services.mastodon import publish
    from app.services.publish.media_selection import PublishMedia

    connection = SimpleNamespace(id=uuid.uuid4(), access_token="tok", token_status="valid", platform="mastodon",
                                 platform_user_id="1@h.social", platform_auth_meta=json.dumps({"instance": "h.social"}))
    monkeypatch.setattr(publish, "_connection", lambda *a: connection)
    monkeypatch.setattr(instagram_publish, "part_in_flight", lambda db, cid, post_id=None: (None, None))
    monkeypatch.setattr(media_selection, "load_publish_media", lambda *a, **kw: [
        PublishMedia(uuid.uuid4(), "k", "audio", "audio/mpeg", 8), PublishMedia(uuid.uuid4(), "p", "image", "image/png", 8)])
    with pytest.raises(HTTPException) as refused:
        await publish.publish_to_mastodon(
            MagicMock(), user_id=uuid.uuid4(), connection_id=uuid.uuid4(), text="hi", post_id=uuid.uuid4(),
            delivery_post_id=None, reply_to=None, media_ids=None, visibility="public", spoiler_text=None,
        )
    assert refused.value.detail == "A Mastodon post takes images, or one video, GIF or audio file alone."
