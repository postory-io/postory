"""The voice as a text style profile: build, render, which text counts."""

from __future__ import annotations

from types import SimpleNamespace

from app.services import voice_profile as vp

VOICE = {
    "tone": " dry, first person ", "punctuation": "few commas", "casing": "lowercase",
    "length": "one line", "emoji": "none", "hashtags": "none",
    "phrases": ["ship it", "", "gm"], "examples": ["x" * 400, "short one"],
}
POSTS = [{"text": "ship it today"}, {"text": "gm builders 🚀 #buildinpublic"}]


def test_the_profile_keeps_the_fields_counters_and_sample():
    profile = vp.build_voice_profile(VOICE, POSTS, "threads")

    assert profile["tone"] == "dry, first person"
    assert profile["phrases"] == ["ship it", "gm"]
    assert profile["examples"][0] == "x" * vp.EXAMPLE_CHARS
    assert profile["sample_size"] == 2
    assert set(profile["counters"]) >= {"avg_length", "pct_with_emoji", "pct_all_caps"}


def test_an_empty_or_broken_answer_builds_nothing():
    assert vp.build_voice_profile(None, POSTS, "x") is None
    assert vp.build_voice_profile({"tone": " ", "examples": ["a"]}, POSTS, "x") is None


def test_the_text_names_each_field_the_measure_and_the_examples():
    text = vp.render_voice_profile(vp.build_voice_profile(VOICE, POSTS, "x"))

    assert text.splitlines()[0] == "Tone: dry, first person"
    assert "Measured over 2 posts:" in text
    assert "Typical phrases: “ship it”; “gm”" in text
    assert "Example posts (style only):\n- " in text
    assert vp.render_voice_profile(None) == ""


def test_a_stored_x_post_reads_with_the_characters_its_author_typed():
    text = vp.render_voice_profile({"tone": "dry", "phrases": ["r&amp;d"], "examples": ["Settings -&gt; Desktop"]})

    assert "“r&d”" in text
    assert "- Settings -> Desktop" in text


def _conn(**kw):
    base = dict(voice_profile=vp.build_voice_profile(VOICE, POSTS, "x"),
                voice_profile_override=None, voice_profile_auto=True,
                voice_matching_enabled=True, id="c", platform="x")
    base.update(kw)
    return SimpleNamespace(**base)


def test_the_users_edit_counts_only_while_auto_is_off():
    assert vp.resolved_voice_text(_conn()).startswith("Tone: dry")
    assert vp.resolved_voice_text(_conn(voice_profile_override="Mine", voice_profile_auto=False)) == "Mine"
    assert vp.resolved_voice_text(
        _conn(voice_profile_override="Mine", voice_profile_auto=True)
    ).startswith("Tone: dry")
    assert vp.resolved_voice_text(
        _conn(voice_profile_override="  ", voice_profile_auto=False)
    ).startswith("Tone: dry"), "an empty edit falls back to the built text"


def test_the_writer_gets_nothing_off_or_under_the_post_minimum(monkeypatch):
    from app.services import voice_corpus

    monkeypatch.setattr(voice_corpus, "voice_corpus_counts", lambda db, conn: (9, 0))
    assert vp.usable_voice_text(None, _conn()) == ""

    monkeypatch.setattr(voice_corpus, "voice_corpus_counts", lambda db, conn: (10, 0))
    assert vp.usable_voice_text(None, _conn()).startswith("Tone: dry")
    assert vp.usable_voice_text(None, _conn(voice_matching_enabled=False)) == ""


def test_a_hand_written_profile_counts_without_posts():
    """LinkedIn shares no posts: the profile the user wrote is the
    writer's at 0 posts; the built one still waits for the minimum. The real
    corpus count is read: LinkedIn has no archive, so it is (0, 0)."""
    linkedin = dict(platform="linkedin", voice_profile=None)
    written = _conn(**linkedin, voice_profile_override="Short and plain.", voice_profile_auto=False)
    assert vp.voice_ready(None, written)
    assert vp.usable_voice_text(None, written) == "Short and plain."
    assert vp.usable_voice_text(None, _conn(**linkedin, voice_profile_override="Short and plain.",
                                            voice_profile_auto=False, voice_matching_enabled=False)) == ""
    assert not vp.voice_ready(None, _conn(**linkedin))
    assert vp.usable_voice_text(None, _conn(**linkedin)) == ""


def test_the_users_edit_counts_under_the_post_minimum_on_a_readable_network(monkeypatch):
    from app.services import voice_corpus

    monkeypatch.setattr(voice_corpus, "voice_corpus_counts", lambda db, conn: (3, 0))
    assert vp.usable_voice_text(None, _conn(voice_profile_override="Mine", voice_profile_auto=False)) == "Mine"
    assert vp.usable_voice_text(None, _conn()) == "", "the built profile still needs the minimum"
