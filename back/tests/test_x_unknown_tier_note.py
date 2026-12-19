"""A post written FOR X with no X account selected keeps its length and says why.

The X tier is unknown (no account, or a Threads/Bluesky one), so nothing caps the
post at 280; the turn tells the user a free X account cannot publish it. The
trigger is structured: the planner's validated destination, the selected
account's platform and the X-weighted length of each part.
"""

import pytest

from app.agents.graph.pipeline.turn_notes import turn_notes as _turn_notes
from app.agents.graph.pipeline.edits import edit_dispatch_node
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import EditOperation, EditPlan, PostPlan
from app.agents.tools.post_limits import TURN_DESTINATION_ACCOUNT_KEY, set_turn_destination, unknown_x_tier_note
from tests.support.fakes.graph import FakeCtx
from tests.test_graph_edit_output_shape import WRITER_SLUG, _pinned_model_config  # noqa: F401

MESSAGE = "Write a long post for X about pricing"
NOTE_ONE = (
    "Free X accounts publish up to 280 characters per post, and this post is longer. "
    "Pick your X account to fit its limit; X Premium publishes it as is."
)


def _state(platform=None, verified_type=None, destination="x", quote="for X", message=MESSAGE):
    state = {"mode": {"name": "Auto", "slug": "auto"}, "posts": [], "_turn_message": message}
    if platform:
        state["social_connection_platform"] = platform
        state["_social_connection_data"] = {"verified_type": verified_type}
    set_turn_destination(state, destination, quote)
    return state


def _post(length=0, parts=None):
    return {"id": "n1", "post": "a" * length, "parts": parts}


def test_no_account_and_300_chars_gets_the_note():
    assert unknown_x_tier_note(_state(), [_post(300)]) == NOTE_ONE


def test_no_account_and_200_chars_gets_none():
    assert unknown_x_tier_note(_state(), [_post(200)]) is None


@pytest.mark.parametrize("platform", ["threads", "bluesky"])
def test_other_platform_selected_and_400_chars_gets_the_note(platform):
    assert unknown_x_tier_note(_state(platform=platform), [_post(400)]) == NOTE_ONE


@pytest.mark.parametrize("platform,verified", [("x", "none"), ("twitter", None), ("x", "blue")])
def test_selected_x_account_gets_none(platform, verified):
    # Free X is capped by resolve_char_limit; Premium publishes 25,000.
    assert unknown_x_tier_note(_state(platform=platform, verified_type=verified), [_post(400)]) is None


@pytest.mark.parametrize("chat", [None, "threads", "x"])
@pytest.mark.parametrize("text_limit,note", [(25000, None), (280, None), (None, NOTE_ONE)])
def test_an_x_account_picked_this_turn_gets_the_note_only_when_its_tier_is_unread(chat, text_limit, note):
    """A picked account on a known tier is capped (280) or fits (25,000); "Pick your X account" was said all
    the same. A post of this turn carries no account of its own yet."""
    state = _state(platform=chat)
    state[TURN_DESTINATION_ACCOUNT_KEY] = {"status": "picked", "id": "c-x", "platform": "x", "text_limit": text_limit}
    assert unknown_x_tier_note(state, [_post(400)]) == note


@pytest.mark.parametrize("status", ["none", "several"])
def test_an_x_destination_on_no_one_account_keeps_the_note(status):
    state = _state()
    state[TURN_DESTINATION_ACCOUNT_KEY] = {"status": status, "id": None, "platform": "x"}
    assert unknown_x_tier_note(state, [_post(400)]) == NOTE_ONE


@pytest.mark.parametrize("destination,quote", [("threads", "for Threads"), (None, "")])
def test_destination_not_x_gets_none(destination, quote):
    assert unknown_x_tier_note(_state(destination=destination, quote=quote), [_post(400)]) is None


def test_destination_carried_from_an_earlier_turn_gets_none():
    # The planner repeats X, but its quote is not in this turn's message.
    state = _state(message="Make another one about onboarding")
    assert unknown_x_tier_note(state, [_post(400)]) is None


def test_x_weighting_counts_a_post_plain_characters_would_pass():
    # 150 CJK characters are 150 code points but weigh 300 on X.
    assert unknown_x_tier_note(_state(), [_post(parts=None) | {"post": "字" * 150}]) == NOTE_ONE


def test_each_thread_part_must_fit():
    assert unknown_x_tier_note(_state(), [_post(parts=["a" * 200, "b" * 200])]) is None
    assert unknown_x_tier_note(_state(), [_post(parts=["a" * 200, "b" * 300])]) == NOTE_ONE


def test_several_posts_say_how_many_are_over():
    note = unknown_x_tier_note(_state(), [_post(300), _post(400), _post(100)])
    assert "2 of these posts are longer" in note and "publishes them as is" in note
    note = unknown_x_tier_note(_state(), [_post(300), _post(100)])
    assert "one of these posts is longer" in note and "publishes it as is" in note


def test_create_turn_notes_carry_it():
    state = _state(destination=None)
    plan = PostPlan(brief="pricing", destination_platform="x", destination_quote="for X")
    norm = normalize_plan(state, plan)
    assert NOTE_ONE in _turn_notes(state, plan, norm, 1, [_post(300)])
    assert NOTE_ONE not in _turn_notes(state, plan, norm, 1, [_post(250)])
    assert NOTE_ONE not in _turn_notes(state, plan, norm, 0, [])


def test_create_turn_with_the_users_own_limit_under_280_gets_none():
    state = _state(destination=None, message="Write a post for X about pricing, under 200 characters")
    plan = PostPlan(brief="pricing", destination_platform="x", destination_quote="for X",
                    length_counts="post_characters", user_char_limit=200, char_limit_quote="under 200 characters")
    norm = normalize_plan(state, plan)
    assert norm.char_limit == 200
    assert NOTE_ONE not in _turn_notes(state, plan, norm, 1, [_post(195)])


def test_create_turn_with_free_x_selected_is_capped_and_gets_no_new_note():
    state = _state(platform="x", verified_type="none", destination=None)
    plan = PostPlan(brief="pricing", destination_platform="x", destination_quote="for X")
    norm = normalize_plan(state, plan)
    assert norm.char_limit == 280
    assert state["_turn_destination_platform"] == "x"
    assert NOTE_ONE not in _turn_notes(state, plan, norm, 1, [_post(280)])


def test_the_request_a_question_was_asked_about_carries_x_into_the_answer():
    # "Write an X post about <product>" -> the facts question -> the answer: the
    # answer's turn may quote the asked request, so X stands and the note fires.
    from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY

    state = _state(destination=None, message="Ember Fig: smoky fig and cedar, out Friday")
    state[ASKED_REQUEST_KEY] = "Write an X post about our new candle scent"
    plan = PostPlan(brief="candle", count=1, count_explicit=True, count_quote="an X post",
                    destination_platform="x", destination_quote="an X post")
    norm = normalize_plan(state, plan)
    assert norm.total_posts == 1
    assert NOTE_ONE in _turn_notes(state, plan, norm, 1, [_post(300)])
    assert NOTE_ONE not in _turn_notes(state, plan, norm, 1, [_post(250)])


def test_no_asked_request_and_the_quote_elsewhere_gets_none():
    state = _state(destination=None, message="Ember Fig: smoky fig and cedar, out Friday")
    plan = PostPlan(brief="candle", destination_platform="x", destination_quote="an X post")
    norm = normalize_plan(state, plan)
    assert NOTE_ONE not in _turn_notes(state, plan, norm, 1, [_post(300)])


def _edit_state(**extra):
    state = {
        "mode": {"name": "Auto", "slug": "auto"},
        "posts": [{"id": "p1", "post": "Original text here", "model": WRITER_SLUG}],
        "_turn_message": "make it longer for X",
    }
    state.update(extra)
    return state


def _longer_plan():
    return EditPlan(
        destination_platform="x", destination_quote="for X",
        operations=[EditOperation(post_id="p1", op="rewrite", instruction="longer")],
    )


@pytest.mark.asyncio
async def test_edit_for_x_with_no_account_keeps_the_length_and_adds_the_note():
    ctx = FakeCtx(_edit_state(), responses=['{"text": "%s", "parts": null}' % ("w" * 320)])
    event = await edit_dispatch_node(ctx, _longer_plan())

    assert event.output["updated"] == 1
    assert event.output["notes"] == [NOTE_ONE]
    assert len(ctx.state["_pending_update:p1"]["content"]) == 320


@pytest.mark.asyncio
async def test_edit_for_x_that_fits_gets_no_note():
    ctx = FakeCtx(_edit_state(), responses=['{"text": "Short and sweet.", "parts": null}'])
    event = await edit_dispatch_node(ctx, _longer_plan())

    assert event.output["updated"] == 1
    assert "notes" not in event.output


# A post whose own saved platform is X, edited or regenerated with no
# destination named this turn and no account selected, is still written for X.
HINT_MESSAGE = "make it much longer, about 400 characters"


def _x_post(length):
    return _post(length) | {"content_platform": "x"}


def test_x_hinted_post_over_280_with_no_destination_and_no_account_gets_the_note():
    state = _state(destination=None, quote="", message=HINT_MESSAGE)
    assert unknown_x_tier_note(state, [_x_post(400)]) == NOTE_ONE


@pytest.mark.parametrize("platform,verified", [("x", "none"), ("x", "blue"), ("twitter", None)])
def test_x_hinted_post_with_a_selected_x_account_gets_none(platform, verified):
    state = _state(platform=platform, verified_type=verified, destination=None, quote="",
                   message=HINT_MESSAGE)
    assert unknown_x_tier_note(state, [_x_post(400)]) is None


def test_x_hinted_post_with_another_account_selected_gets_none():
    # The selected account's platform is the turn's target (content_platform_for_turn).
    state = _state(platform="bluesky", destination=None, quote="", message=HINT_MESSAGE)
    assert unknown_x_tier_note(state, [_x_post(400)]) is None


def test_x_hinted_post_rewritten_for_bluesky_this_turn_gets_none():
    state = _state(destination="bluesky", quote="for Bluesky",
                   message="make it much longer for Bluesky")
    assert unknown_x_tier_note(state, [_x_post(400)]) is None


def test_x_hinted_post_under_280_gets_none():
    state = _state(destination=None, quote="", message=HINT_MESSAGE)
    assert unknown_x_tier_note(state, [_x_post(250)]) is None


def test_only_the_x_hinted_posts_count_without_a_destination():
    state = _state(destination=None, quote="", message=HINT_MESSAGE)
    other = _post(400) | {"content_platform": "threads"}
    assert unknown_x_tier_note(state, [other, _post(400)]) is None
    note = unknown_x_tier_note(state, [other, _x_post(400)])
    assert "one of these posts is longer" in note


def test_regenerated_x_post_turn_notes_carry_it():
    # The typed regeneration stages the replacement with the targets' X hint.
    state = _state(destination=None, quote="", message=HINT_MESSAGE)
    plan = PostPlan(brief="longer")
    norm = normalize_plan(state, plan)
    assert NOTE_ONE in _turn_notes(state, plan, norm, 1, [_x_post(400)])
    assert NOTE_ONE not in _turn_notes(state, plan, norm, 1, [_x_post(250)])


@pytest.mark.asyncio
async def test_edit_of_an_x_post_with_no_destination_adds_the_note():
    state = _edit_state(_turn_message=HINT_MESSAGE)
    state["posts"][0]["content_platform"] = "x"
    ctx = FakeCtx(state, responses=['{"text": "%s", "parts": null}' % ("w" * 400)])
    plan = EditPlan(operations=[EditOperation(post_id="p1", op="rewrite", instruction="longer")])
    event = await edit_dispatch_node(ctx, plan)

    assert event.output["updated"] == 1
    assert event.output["notes"] == [NOTE_ONE]
    assert ctx.state["_pending_update:p1"]["content_platform"] == "x"


def test_a_card_on_no_account_gets_the_note_in_an_x_chat():
    """An X card the user took every account off, made 622 chars in a chat on a
    free X account — nothing capped it, so the reply says a free X account cannot publish it."""
    from app.services.studio_drafts import ACCOUNTS_CLEARED_KEY

    state = _state(platform="x", destination=None, quote=None)
    state["posts"] = [{"id": "n1", "content_platform": "x", ACCOUNTS_CLEARED_KEY: True}]
    update = {"post_id": "n1", "content": "a" * 622}
    assert unknown_x_tier_note(state, [update]) == NOTE_ONE
    state["posts"][0]["content_platform"] = "linkedin"
    assert unknown_x_tier_note(state, [update]) is None
    state["posts"][0].pop(ACCOUNTS_CLEARED_KEY)
    state["posts"][0]["content_platform"] = "x"
    assert unknown_x_tier_note(state, [update]) is None  # on the chat's X account: capped there
