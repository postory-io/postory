"""The writing brief's pure facts."""

from types import SimpleNamespace

from app.mcp import writing_brief_ops as ops


def _conn(platform, verified_type=None):
    return SimpleNamespace(platform=platform, verified_type=verified_type)


def test_x_free_account_gets_280_and_premium_gets_long_posts():
    free = ops.platform_facts(_conn("x", "none"))
    paid = ops.platform_facts(_conn("x", "blue"))
    assert free["max_chars_per_post"] == 280 and free["premium"] is False
    assert paid["max_chars_per_post"] > 280 and paid["premium"] is True


def test_threads_and_bluesky_limits():
    assert ops.platform_facts(_conn("threads"))["max_chars_per_post"] == 500
    assert ops.platform_facts(_conn("bluesky"))["max_chars_per_post"] == 300


def test_length_facts_counts_parts_needed():
    facts = ops.length_facts("a" * 411, ops.platform_facts(_conn("x")), "format")
    assert facts == {"chars": 411, "limit": 280, "over_by": 131, "parts_needed_as_thread": 2}



def _account_part(monkeypatch, posting_language):
    import app.database

    conn = SimpleNamespace(
        id="c1", platform_username="me", platform="x", verified_type="none",
        posting_language=posting_language,
    )
    monkeypatch.setattr(app.database, "SessionLocal", lambda: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(ops, "read_scope_connections", lambda *a: ([conn], ["c1"], {}))
    return ops.account_part(SimpleNamespace(user_id="u"), None)


def test_account_part_carries_a_read_posting_language(monkeypatch):
    assert _account_part(monkeypatch, "English")["posting_language"] == "English"


def test_account_part_omits_an_unread_or_unclear_posting_language(monkeypatch):
    assert "posting_language" not in _account_part(monkeypatch, None)
    assert "posting_language" not in _account_part(monkeypatch, "")


def test_new_post_facts_carry_link_and_language():
    for task in ("create", "thread"):
        assert ops.LINK_FACT in ops.TASK_FACTS[task]
        assert ops.LANGUAGE_FACT in ops.TASK_FACTS[task]
    assert ops.LINK_FACT not in ops.TASK_FACTS["format"]


def _norm(text):
    return " ".join(text.split())


def test_no_invented_creator_commitment():
    thread = _norm(" ".join(ops.TASK_FACTS["thread"]))
    assert "each part adds one distinct point, never a promise by the creator they did not make." in thread
    conventions = _norm(" ".join(ops.CONVENTIONS))
    assert (
        "No stance, self-label ('building in public', 'just getting started'), plan, promise or closing line "
        "that commits the creator ('I'll report back') unless the user or the source said it; "
        "a tone word is no such fact."
    ) in conventions
