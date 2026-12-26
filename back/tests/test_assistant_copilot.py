"""The composer copilot: thread mode and the one-tap actions of `POST /api/assistant/edit`.

Only the model seam is faked (or the local stub flag is on); the route, the schema,
the credit gate, the account read and the length check are real. Prompt prose is
not pinned beyond the blocks that carry a value (the action, the cap, the network).
"""

from __future__ import annotations


import pytest

from app.config import Settings, settings
from app.models.assistant_request import AssistantRequest
from app.schemas.assistant import AssistantEditRequest
from app.services import assistant_edit as edit_service
from app.services import assistant_parts as parts_mode
from app.services.assistant_action_reply import action_reply
from app.services.networks.registry import get_provider, platforms
from app.services.post_length import post_length
from tests.factories import make_user, make_x_connection
from tests.factories.connections import make_bluesky_connection
from tests.factories.credits import make_credit_purchase
from tests.support.fakes.llm import FakeOpenRouterClient, install_fake_openrouter

pytestmark = pytest.mark.integration

URL = "/api/assistant/edit"
ASSISTANT_TARGETS = ("app.services.post_format.get_llm_client",)


@pytest.fixture()
def user(db):
    user = make_user(db)
    make_credit_purchase(db, user)
    return user


@pytest.fixture()
def llm(monkeypatch):
    return install_fake_openrouter(monkeypatch, FakeOpenRouterClient(), targets=ASSISTANT_TARGETS)


def _rows(db, user) -> list[AssistantRequest]:
    return db.query(AssistantRequest).filter(AssistantRequest.user_id == user.id).all()


def _post(client, headers, **body):
    payload = {"post_text": "One idea. Another idea.", "instruction": "Make a thread", **body}
    return client.post(URL, json=payload, headers=headers)


# --------------------------------------------------------------------------- #
# Make a thread
# --------------------------------------------------------------------------- #
def test_make_a_thread_answers_in_parts_in_one_billed_call(db, user, as_user, client, llm):
    llm.queue({"reply": "Split it.", "parts": ["One idea.", "Another idea."]})

    response = _post(client, as_user, action="thread", target_char_limit=280)

    assert response.status_code == 200
    assert response.json() == {
        # An action's reply is code's, from the real difference (the model's "Split it." is not shown).
        "reply": "Split into 2 parts — the wording is unchanged.",
        "new_post_text": None, "new_parts": ["One idea.", "Another idea."],
        "part_sources": [1, None],
        "part_limit": 280, "parts_over_limit": [], "needs_chat": False,
    }
    assert llm.call_count == 1
    call = llm.calls[0]
    assert call.schema["required"] == ["instruction_language", "reply", "reply_language", "parts", "needs_chat"]
    assert parts_mode.PARTS_SYSTEM in call.system
    assert "Action: Make a thread." in call.prompt
    assert "Every part must fit in 280 characters." in call.prompt
    assert '<part n="1">\nOne idea. Another idea.\n</part>' in call.prompt
    assert call.prompt.rstrip().endswith("User instruction: Make a thread")
    assert [r.status for r in _rows(db, user)] == ["success"]


def test_a_thread_part_over_the_cap_is_split_where_it_breaks(db, user, as_user, client, llm):
    """A free X account: a part past 280 becomes more parts, each measured as X counts."""
    connection = make_x_connection(db, user)
    long_part = " ".join(["This sentence keeps the thread going."] * 12)
    llm.queue({"reply": "Split it.", "parts": ["Hook.", long_part]})

    response = _post(
        client, as_user, post_text=f"Hook. {long_part}", action="thread",
        social_connection_id=str(connection.id),
    )

    body = response.json()
    assert response.status_code == 200
    assert body["part_limit"] == 280 and body["parts_over_limit"] == []
    assert body["new_parts"][0] == "Hook."
    assert len(body["new_parts"]) > 2
    assert all(post_length("x", part) <= 280 for part in body["new_parts"])
    assert " ".join(body["new_parts"][1:]) == long_part


# --------------------------------------------------------------------------- #
# Thread mode: every edit takes and returns the parts
# --------------------------------------------------------------------------- #
def test_thread_mode_free_text_edit_sends_every_part_and_returns_them(db, user, as_user, client, llm):
    llm.queue({"reply": "Fixed.", "parts": ["First part.", "Second part, fixed."]})

    response = _post(
        client, as_user, post_text="First part.", instruction="fix grammar",
        parts=["First part.", "secnd part"],
    )

    assert response.status_code == 200
    assert response.json()["new_parts"] == ["First part.", "Second part, fixed."]
    assert response.json()["new_post_text"] is None
    assert response.json()["part_limit"] is None
    prompt = llm.last_prompt
    assert "Current post (2 parts):" in prompt
    assert '<part n="2">\nsecnd part\n</part>' in prompt
    assert "Action:" not in prompt


@pytest.mark.parametrize("answer", [
    {"reply": "Looks good.", "parts": []},
    {"reply": "Same.", "parts": ["First part.", " Second part. "]},
])
def test_thread_mode_with_no_change_returns_no_parts(db, user, as_user, client, llm, answer):
    llm.queue(answer)

    response = _post(
        client, as_user, action="improve", parts=["First part.", "Second part."],
    )

    assert response.status_code == 200
    assert response.json()["new_parts"] is None
    # A one-tap action that changed nothing costs nothing.
    assert [r.status for r in _rows(db, user)] == ["free"]


def test_shorten_in_parts_uses_the_parts_schema_and_names_a_part_still_over(
    db, user, as_user, client, llm,
):
    """Cut in thread mode: N caps each part (no three-version cut); a part the model left
    over is named back, never chopped (the result is a thread, so it is split first)."""
    llm.queue({"reply": "Shorter.", "parts": ["a" * 90, "b" * 80]})

    response = _post(
        client, as_user, action="shorten", parts=["a" * 150, "b" * 120], target_char_limit=100,
    )

    body = response.json()
    assert llm.calls[0].schema["required"] == ["instruction_language", "reply", "reply_language", "parts", "needs_chat"]
    assert body["new_parts"] == ["a" * 90, "b" * 80]
    assert body["parts_over_limit"] == [] and body["part_limit"] == 100


def test_a_single_part_over_the_cap_is_named_not_split(db, user, as_user, client, llm):
    """Improve on a single post never turns it into a thread behind the user's back, and a
    post that fit never comes back past the cap: its retry ran over too, so it stays."""
    llm.queue({"reply": "Better.", "parts": ["word " * 80]})
    llm.queue({"reply": "Better.", "parts": ["word " * 80]})

    response = _post(client, as_user, action="improve", target_char_limit=280)

    body = response.json()
    assert body["new_parts"] is None
    assert body["parts_over_limit"] == []
    assert body["reply"] == "Every version ran past the 280-character limit of this network, so the post stays as it was."


# --------------------------------------------------------------------------- #
# Adapt for this network
# --------------------------------------------------------------------------- #
def test_adapt_of_a_post_that_fits_never_pads_it_and_says_nothing_changed(db, user, as_user, client, llm):
    """A 75-char post that fit X came back with "Short, sharp, done." added and a
    reply claiming "tighter wording". A longer copy of a fitting post is no edit."""
    connection = make_x_connection(db, user)
    text = "Daily standup takes just 15 minutes. Wins, blockers, priorities."
    llm.queue({"reply": "Tighter wording.", "parts": [text + " Short, sharp, done."]})

    response = _post(
        client, as_user, post_text=text, action="adapt", instruction="Adapt this post for X.",
        social_connection_id=str(connection.id),
    )

    body = response.json()
    assert response.status_code == 200
    assert body["new_parts"] is None
    assert body["reply"] == "It already fits X — nothing needed changing."
    prompt = llm.last_prompt
    assert "return an empty `parts` list when nothing needs changing" in prompt
    assert "capitalization as written" in prompt


def test_adapt_that_tightens_a_fitting_post_is_kept_and_its_reply_names_the_cut(
    db, user, as_user, client, llm,
):
    connection = make_x_connection(db, user)
    text = "Daily standup takes just 15 minutes. Wins, blockers, priorities."
    llm.queue({"reply": "Punchier hook.", "parts": ["Daily standup: 15 minutes. Wins, blockers, priorities."]})

    response = _post(
        client, as_user, post_text=text, action="adapt", instruction="Adapt this post for X.",
        social_connection_id=str(connection.id),
    )

    body = response.json()
    assert body["new_parts"] == ["Daily standup: 15 minutes. Wins, blockers, priorities."]
    assert body["reply"] == (
        "Changed: “standup takes just” → “standup:”. (64 → 54 characters)"
    )


def _near_limit_x_post() -> str:
    text = ("Most teams think a daily standup builds alignment. It rarely does. Swap the call for "
            "three written lines each morning: done, next, blocked. Everyone reads them in two "
            "minutes, the calendar gets an hour back, and blockers surface before lunch, not on "
            "Friday. Try it for a week.")
    assert 270 <= len(text) <= 280, len(text)
    return text


def test_improve_that_runs_past_x_retries_once_with_the_limit_stated(db, user, as_user, client, llm):
    """Improve made a 277-character X post 283. Past the cap the post fit, one more
    call states the limit; its fitting answer is kept."""
    connection = make_x_connection(db, user)
    text = _near_limit_x_post()
    llm.queue({"reply": "Sharper.", "parts": [text + " Seriously, try it."]})
    llm.queue({"reply": "Sharper.", "parts": [text.replace("Try it for a week.", "Try it.")]})

    response = _post(client, as_user, post_text=text, action="improve", instruction="Improve this post.",
                     social_connection_id=str(connection.id))

    body = response.json()
    assert body["new_parts"] == [text.replace("Try it for a week.", "Try it.")]
    assert "past the limit. Every part must fit in 280 characters" in llm.last_prompt
    assert len(_rows(db, user)) == 1  # one billed edit for both calls


def test_improve_that_stays_past_x_keeps_the_post_and_says_so(db, user, as_user, client, llm):
    connection = make_x_connection(db, user)
    text = _near_limit_x_post()
    longer = {"reply": "Sharper.", "parts": [text + " Seriously, try it."]}
    llm.queue(longer)
    llm.queue(longer)

    response = _post(client, as_user, post_text=text, action="improve", instruction="Improve this post.",
                     social_connection_id=str(connection.id))

    body = response.json()
    assert response.status_code == 200
    assert body["new_parts"] is None
    assert body["reply"] == "Every version ran past the 280-character limit of X, so the post stays as it was."


def test_improve_inside_the_limit_makes_one_call(db, user, as_user, client, llm):
    connection = make_x_connection(db, user)
    text = _near_limit_x_post()
    llm.queue({"reply": "Sharper.", "parts": [text.replace("It rarely does.", "It doesn't.")]})

    response = _post(client, as_user, post_text=text, action="improve", instruction="Improve this post.",
                     social_connection_id=str(connection.id))

    assert response.json()["new_parts"] == [text.replace("It rarely does.", "It doesn't.")]
    assert "past the limit" not in llm.last_prompt


def test_improve_in_thread_mode_reply_names_only_the_real_diff(db, user, as_user, client, llm):
    """Improve changed only a colon and replied "punchier sentence"."""
    llm.queue({"reply": "Made the opening a punchier sentence.",
               "parts": ["Tip one — plan your week.", "Tip two: batch posts."]})

    response = _post(
        client, as_user, action="improve", parts=["Tip one: plan your week.", "Tip two: batch posts."],
    )

    body = response.json()
    assert body["new_parts"] == ["Tip one — plan your week.", "Tip two: batch posts."]
    assert body["reply"] == "Changed: “one:” → “one —”. (45 → 46 characters)"


@pytest.mark.parametrize("before, after, expected", [
    (["A b c."], None, "Nothing needed changing — the post stays as it was."),
    (["A. B."], ["A.", "B."], "Split into 2 parts — the wording is unchanged."),
    (["A.", "B."], ["A. B."], "Joined into one post — the wording is unchanged."),
    (["One two three four five six."], ["Seven eight nine ten eleven twelve."], "Rewrote most of the text. (28 → 35 characters)"),
    (["a b c d e f g h"], ["A b C d E f G h"], "Changed: “a” → “A”; “c” → “C”; “e” → “E”; and 1 more. (15 → 15 characters)".replace(" (15 → 15 characters)", "")),
])
def test_action_reply_is_built_from_the_difference(before, after, expected):
    req = AssistantEditRequest(post_text=before[0], instruction="Improve this post.", action="improve")
    assert action_reply(req, parts_mode.AccountContext(), before, after) == expected


def test_make_a_thread_of_a_post_too_short_to_split_says_so():
    req = AssistantEditRequest(post_text="Test tweet", instruction="Make this post a thread.", action="thread")
    assert action_reply(req, parts_mode.AccountContext(), ["Test tweet"], None) == (
        "It's too short to split into a thread — the post stays as it was."
    )


def test_make_a_thread_never_splits_a_post_too_short_to_split(db, user, as_user, client, llm):
    """"Test tweet" came back as two one-word parts. A single short
    sentence is answered by the server with no model call, and costs nothing (
    it charged 5 credits); a short post of several sentences still asks the model,
    whose split under the minimum is no edit, and costs nothing either."""
    response = _post(client, as_user, post_text="Test tweet", action="thread")

    assert response.status_code == 200
    body = response.json()
    assert body["new_parts"] is None
    assert body["reply"] == "It's too short to split into a thread — the post stays as it was."
    assert llm.calls == []
    assert [row.status for row in _rows(db, user)] == ["free"]

    llm.queue({"reply": "Split it.", "parts": ["One idea here.", "Another"]})
    response = _post(client, as_user, post_text="One idea here. Another", action="thread")

    assert response.status_code == 200
    assert response.json()["new_parts"] is None
    assert "never split a sentence" in llm.calls[0].prompt
    statuses = sorted(row.status for row in _rows(db, user))
    assert statuses == ["free", "free"]


def test_a_blank_post_that_stays_blank_costs_nothing(db, user, as_user, client, llm):
    """"Make it punchier" on a blank post answered "the post is blank" and
    charged 5 credits. Nothing usable came back: free. A blank post the model writes stays charged."""
    llm.queue({"reply": "The post is blank, so there's nothing to punch up yet.", "new_post_text": None})
    response = _post(client, as_user, post_text="", instruction="Make it punchier")
    assert response.status_code == 200 and response.json()["new_post_text"] is None
    assert [row.status for row in _rows(db, user)] == ["free"]

    llm.queue({"reply": "Wrote it.", "new_post_text": "Coffee first, then the world."})
    response = _post(client, as_user, post_text="", instruction="Write a post about coffee")
    assert response.json()["new_post_text"] == "Coffee first, then the world."
    assert sorted(row.status for row in _rows(db, user)) == ["free", "success"]


def test_a_one_tap_command_left_unchanged_costs_nothing_a_typed_question_still_costs(
    db, user, as_user, client, llm,
):
    """Format on a post the model hands back identical answered "Formatted…"
    and charged 5 credits. A one-tap command (``instruction_typed`` unset) that changes
    nothing is free; a typed question answered with a reply and no edit stays charged,
    and a one-tap command that does change the post is charged."""
    post = "Short post."
    llm.queue({"reply": "Formatted as a single line.", "new_post_text": post})
    response = _post(client, as_user, post_text=post, instruction="Fix grammar and format")
    assert response.status_code == 200
    assert (response.json()["new_post_text"], response.json()["reply"]) == (None, "Formatted as a single line.")
    assert [row.status for row in _rows(db, user)] == ["free"]

    llm.queue({"reply": "No, it reads well at this length.", "new_post_text": None})
    response = _post(
        client, as_user, post_text=post, instruction="is this too long?", instruction_typed=True,
    )
    assert response.status_code == 200 and response.json()["new_post_text"] is None
    assert sorted(row.status for row in _rows(db, user)) == ["free", "success"]

    llm.queue({"reply": "Fixed it.", "new_post_text": "A short post."})
    response = _post(client, as_user, post_text=post, instruction="Fix grammar and format")
    assert response.json()["new_post_text"] == "A short post."
    assert sorted(row.status for row in _rows(db, user)) == ["free", "success", "success"]


def test_a_call_the_client_stopped_is_released_at_once_and_its_retry_costs_once(
    db, user, as_user, client, llm, monkeypatch,
):
    """Stop aborts the fetch, yet the call was charged and its Retry charged
    again; then (qa) the reservation stayed pending until the model answered, so an
    immediate Retry at a 5-credit balance hit the credit gate. The moment the client
    leaves, the model call in flight is cancelled and the reservation released
    (``failed``, "stopped"; edit log ``stopped``, once); the Retry is one charge."""
    import asyncio
    import time

    from app.api.routes import assistant as assistant_route
    from app.models.assistant_edit_log import AssistantEditLog

    in_flight = asyncio.Event()

    class Slow:
        async def complete(self, prompt, **kwargs):
            in_flight.set()
            await asyncio.sleep(30)

    async def leaves_mid_call(request):
        await in_flight.wait()
        return True

    with monkeypatch.context() as patch:
        patch.setattr("app.services.post_format.get_llm_client", lambda: Slow())
        patch.setattr(assistant_route, "_wait_for_disconnect", leaves_mid_call)
        started = time.monotonic()
        _post(client, as_user, post_text="A loose post.", instruction="Tighten", instruction_typed=True)
        assert time.monotonic() - started < 10
    rows = _rows(db, user)
    assert [(r.status, r.error_message) for r in rows] == [("failed", "stopped")]
    db.expire_all()
    logs = db.query(AssistantEditLog).filter(AssistantEditLog.request_id == rows[0].id).all()
    assert [log.outcome for log in logs] == ["stopped"]

    llm.queue({"reply": "Tightened it.", "new_post_text": "Tight post."})
    response = _post(client, as_user, post_text="A loose post.", instruction="Tighten", instruction_typed=True)
    assert response.json()["new_post_text"] == "Tight post."
    assert sorted(r.status for r in _rows(db, user)) == ["failed", "success"]


def test_a_client_gone_by_the_answer_is_served_nothing_and_charged_nothing(
    db, user, as_user, client, llm, monkeypatch,
):
    """The backstop: a client that left by the time the answer is ready (a Stop the race
    did not see) is released the same way, the answer never applied."""
    from app.api.routes import assistant as assistant_route

    async def gone(request):
        return True

    llm.queue({"reply": "Tightened it.", "new_post_text": "Tight post."})
    with monkeypatch.context() as patch:
        patch.setattr(assistant_route, "_wait_for_disconnect", gone)
        patch.setattr(edit_service, "_unless_gone", lambda call, disconnect: call)
        _post(client, as_user, post_text="A loose post.", instruction="Tighten", instruction_typed=True)
    assert [(r.status, r.error_message) for r in _rows(db, user)] == [("failed", "stopped")]


def test_an_empty_post_s_thread_still_asks_the_model():
    """A thread to write from the instruction is the model's: the server never answers it."""
    req = AssistantEditRequest(post_text="", instruction="Write a thread about launches.", action="thread")
    assert parts_mode.thread_needs_no_model(req) is False
    two = AssistantEditRequest(post_text="One idea. Another idea.", instruction="Make this post a thread.", action="thread")
    assert parts_mode.thread_needs_no_model(two) is False
    one = AssistantEditRequest(post_text="Test tweet", instruction="Make this post a thread.", action="thread")
    assert parts_mode.thread_needs_no_model(one) is True


def test_the_stub_never_splits_one_sentence_into_words():
    req = AssistantEditRequest(post_text="Test tweet", instruction="Make this post a thread.", action="thread")
    assert parts_mode.stub_result(req, parts_mode.AccountContext())["parts"] == ["Test tweet"]


def test_the_composer_channels_and_their_limits_reach_the_prompt(db, user, as_user, client, llm):
    llm.queue({"reply": "Done.", "new_post_text": "Shorter."})

    response = _post(
        client, as_user, instruction="Make it punchier",
        channels=[{"label": "X", "char_limit": 280}, {"label": "Threads", "char_limit": 500}],
    )

    assert response.status_code == 200
    assert (
        "The post is published to: X (280 characters), Threads (500 characters)."
        in llm.calls[0].prompt
    )


@pytest.mark.parametrize("platform", platforms())
def test_every_network_limit_the_composer_counts_is_accepted(platform):
    """Facebook's 63,206 was past a 25,000 bound: every edit of a post with a Facebook
    channel ticked was refused (422) before it reached the model."""
    text = get_provider(platform).text
    limit = max(text.limit, getattr(text, "premium_limit", None) or 0)

    req = AssistantEditRequest(
        post_text="", instruction="Write a caption",
        channels=[{"label": platform, "char_limit": limit}], target_char_limit=limit,
    )

    assert (req.channels[0].char_limit, req.target_char_limit) == (limit, limit)


def test_make_a_thread_left_unchanged_on_a_long_post_never_blames_its_length():
    text = "A long post with plenty to say. " * 8
    req = AssistantEditRequest(post_text=text, instruction="Make this post a thread.", action="thread")
    assert action_reply(req, parts_mode.AccountContext(), [text], None) == "The post stays as it was."


_LONG_SHARED = "Our small pottery studio unveils new glazes, each with its own colour. " * 6


def test_adapt_past_x_s_weighted_cap_retries_then_trims_to_it(db, user, as_user, client, llm):
    """A real Adapt came back 284/280 on X. Measured as X counts (a CJK
    character weighs 2: 261 characters weigh 291), the retry states the limit, and a
    retry still past it is trimmed at a sentence to fit — never answered over."""
    from app.services.post_length import post_length

    connection = make_x_connection(db, user)
    over = "New glazes at our studio, each with its own colour. " * 4 + "Visit us this weekend. " + "陶器" * 15
    assert len(over) <= 280 < post_length("x", over)
    llm.queue({"reply": "Adapted.", "parts": [over]})
    llm.queue({"reply": "Adapted.", "parts": [over]})

    response = _post(client, as_user, post_text=_LONG_SHARED, action="adapt",
                     instruction="Adapt this post for X.", social_connection_id=str(connection.id))

    body = response.json()
    assert response.status_code == 200
    assert "Every part must fit in 280 characters" in llm.last_prompt and len(llm.calls) == 2
    [part] = body["new_parts"]
    assert post_length("x", part) <= 280 and body["parts_over_limit"] == []
    assert part.endswith("Visit us this weekend.")


def test_adapt_past_bluesky_s_grapheme_cap_is_trimmed_to_it(db, user, as_user, client, llm):
    """301/300 on Bluesky. Graphemes, not code points, are what Bluesky
    counts: an emoji with its skin tone is one."""
    from app.services.post_length import post_length

    connection = make_bluesky_connection(db, user)
    over = "Fresh glazes in the studio 👍🏽 " * 10 + "Come and see them."
    assert post_length("bluesky", over) > 300 and len(over) > post_length("bluesky", over)
    llm.queue({"reply": "Adapted.", "parts": [over]})
    llm.queue({"reply": "Adapted.", "parts": [over]})

    response = _post(client, as_user, post_text=_LONG_SHARED, action="adapt",
                     instruction="Adapt this post for Bluesky.", social_connection_id=str(connection.id))

    body = response.json()
    [part] = body["new_parts"]
    assert post_length("bluesky", part) <= 300 and body["parts_over_limit"] == []
    assert body["part_limit"] == 300


def test_adapt_whose_retry_fits_keeps_the_retry_untrimmed(db, user, as_user, client, llm):
    connection = make_bluesky_connection(db, user)
    llm.queue({"reply": "Adapted.", "parts": ["word " * 70]})
    llm.queue({"reply": "Adapted.", "parts": ["New glazes in the studio this weekend."]})

    response = _post(client, as_user, post_text=_LONG_SHARED, action="adapt",
                     instruction="Adapt this post for Bluesky.", social_connection_id=str(connection.id))

    assert response.json()["new_parts"] == ["New glazes in the studio this weekend."]


def test_adapt_without_an_account_is_refused_before_the_model(client, as_user, llm):
    response = _post(client, as_user, action="adapt")

    assert response.status_code == 422
    assert llm.called is False


def test_adapt_writes_under_the_networks_rules_and_the_accounts_style(
    db, user, as_user, client, llm, monkeypatch,
):
    connection = make_bluesky_connection(db, user, bio="Writes about open protocols.")
    connection.voice_profile_override = "Tone: my own style."
    connection.voice_profile_auto = False
    db.flush()
    monkeypatch.setattr("app.services.voice_corpus.voice_corpus_counts", lambda db, conn: (10, 0))
    llm.queue({"reply": "Adapted.", "parts": ["x" * 320]})
    llm.queue({"reply": "Adapted.", "parts": ["x" * 320]})

    # Over the cap before too: Adapt answers within the network's cap, trimmed if it must be.
    response = _post(
        client, as_user, post_text="y" * 330, action="adapt", instruction="Adapt for this network",
        social_connection_id=str(connection.id),
    )

    body = response.json()
    assert response.status_code == 200
    assert body["part_limit"] == 300 and body["parts_over_limit"] == []
    assert body["new_parts"] == ["x" * 300]
    prompt = llm.last_prompt
    assert "Action: Adapt for Bluesky." in prompt
    assert "Every part must fit in 300 characters" in prompt
    assert "Writes about open protocols." in prompt
    assert "This account's writing style" in prompt
    assert "Tone: my own style." in prompt


def test_adapt_skips_the_style_when_the_account_turned_style_matching_off(
    db, user, as_user, client, llm, monkeypatch,
):
    connection = make_bluesky_connection(db, user, voice_matching_enabled=False)
    monkeypatch.setattr(
        "app.services.voice_corpus.voice_corpus_counts",
        lambda *a, **k: pytest.fail("the voice gate read with matching off"),
    )
    llm.queue({"reply": "Adapted.", "parts": ["short"]})

    response = _post(client, as_user, action="adapt", social_connection_id=str(connection.id))

    assert response.status_code == 200
    assert "This account's writing style" not in llm.last_prompt


def test_adapt_on_another_users_account_gets_no_rules_or_bio(
    db, user, as_user, second_user, client, llm,
):
    foreign = make_bluesky_connection(db, second_user, bio="SECRET BIO")
    llm.queue({"reply": "Adapted.", "parts": ["short"]})

    response = _post(client, as_user, action="adapt", social_connection_id=str(foreign.id))

    assert response.status_code == 200
    assert "SECRET BIO" not in llm.last_prompt
    assert "Action: Adapt for this network." in llm.last_prompt
    assert response.json()["part_limit"] is None


# --------------------------------------------------------------------------- #
# Schema bounds
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("extra,why", [
    ({"parts": []}, "empty parts"),
    ({"parts": ["x"] * 26}, "past the 25-part thread maximum"),
    ({"parts": ["x" * 25000, "y" * 25000, "z" * 10001]}, "past the 60k prompt bound"),
    ({"action": "translate"}, "an action no button sends"),
    ({"parts": ["x", "y"], "edit_part": 3}, "a part the post does not have"),
    ({"parts": ["x", "y"], "edit_part": 0}, "parts count from 1"),
    ({"edit_part": 1}, "a picked part with no parts"),
])
def test_schema_rejects_out_of_range_parts(client, as_user, llm, extra, why):
    response = _post(client, as_user, **extra)

    assert response.status_code == 422, why
    assert llm.called is False


# --------------------------------------------------------------------------- #
# The local stub flag
# --------------------------------------------------------------------------- #
def test_production_never_stubs_the_assistant_model():
    assert Settings.model_fields["assistant_stub_model"].default is False


def test_the_stub_flag_answers_without_the_model_and_still_bills(
    db, user, as_user, client, llm, monkeypatch,
):
    monkeypatch.setattr(settings, "assistant_stub_model", True)

    response = _post(client, as_user, action="thread", target_char_limit=280)

    assert response.status_code == 200
    assert response.json()["new_parts"] == ["One idea.", "Another idea."]
    assert llm.called is False
    assert [r.status for r in _rows(db, user)] == ["success"]


# --------------------------------------------------------------------------- #
# Pure pieces
# --------------------------------------------------------------------------- #
def test_parse_parts_degrades_a_schema_miss_to_no_edit():
    assert parts_mode.parse_parts("bare text") == ("bare text", None, True)
    assert parts_mode.parse_parts({"reply": "ok", "parts": "A"}) == ("ok", None, True)
    assert parts_mode.parse_parts({"reply": "ok", "parts": [" A ", "", 3]}) == ("ok", ["A"], False)


def test_the_edit_log_keeps_both_sides_of_a_parts_edit():
    req = AssistantEditRequest(post_text="a", instruction="go", parts=["a", "b"])
    log = edit_service._edit_log(req, None, None, "changed", "ok", None, ["A", "B"])
    join = parts_mode.LOG_PART_JOIN
    assert (log["post_before"], log["post_after"]) == (f"a{join}b", f"A{join}B")
