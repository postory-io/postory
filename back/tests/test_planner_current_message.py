"""The current message's own count and language.

QA found two creation defects on the local stack:
- after "write 3 short posts", "write a post about morning walks" made 3 posts:
  the planner carried the earlier count into the new turn;
- on the Ukrainian UI, "…" (valid Ukrainian and valid
  Russian) came out in Russian: the UI's language never reached the agent.
"""

import pytest

from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.planner import DEFAULT_COUNT
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.graph.posts_workflow import posts_entry_node
from app.agents.tools.handoff import HANDOFF_BRIEF_KEY
from app.schemas.session import SendMessageRequest
from tests.support.fakes.graph import FakeCtx

AFTER_THREE = "User: write 3 short posts about coffee\nAssistant: Created!"
AFTER_FIVE = "User: write 5 posts about coffee\nAssistant: Created!"


def _state(message, **extra):
    state = {"mode": {"name": "Auto", "slug": "auto"}, "posts": [], "_turn_message": message}
    state.update(extra)
    return state


def _total(message, plan, **extra):
    return normalize_plan(_state(message, **extra), plan).total_posts


# --- count -------------------------------------------------------------------
# The count is the planner's; code only checks that its count_quote is this
# turn's words. A count quoted from an earlier turn falls back to the default.

@pytest.mark.parametrize("planned", [
    PostPlan(brief="walks", count=3, count_explicit=True, count_quote="3 short posts"),
    PostPlan(brief="walks", count=3, count_explicit=True),  # no quote at all
])
def test_a_count_carried_from_history_falls_back_to_the_default(planned):
    assert _total("write a post about morning walks", planned, _turn_tail=AFTER_THREE) == DEFAULT_COUNT


@pytest.mark.parametrize("message, count, quote", [
    ("write a post about morning walks", 1, "a post"),
    ("write 2 posts about tea", 2, "2 posts"),
    ("напиши один пост про чай", 1, "один пост"),
    ("Напиши пост про маркетинг.", 1, "напиши пост"),
    ("same again about tea", 5, "same again"),
    ("napisz dwa posty o kawie", 2, "dwa posty"),
    ("one more", 1, "One More"),  # case and spacing are ignored
    ("Make 30   more captions", 30, "30 more captions"),
    # One caption for a photo is one post, not the default three.
    ("Придумай підпис під це фото: скільки агентів одночасно", 1, "підпис під це фото"),
    ("Write a caption for this photo", 1, "a caption"),
    ("Напиши 3 підписи під це фото", 3, "3 підписи"),
])
def test_a_quoted_count_stands(message, count, quote):
    plan = PostPlan(brief="tea", count=count, count_explicit=True, count_quote=quote)
    assert _total(message, plan, _turn_tail=AFTER_FIVE) == min(count, 10)


# The planner's quote dropped an adjective («…» for «…»)
# and the exact-span check threw the count away: one post asked, three made.
@pytest.mark.parametrize("message, count, quote", [
    ("Напиши один короткий пост українською про ранкову каву", 1, "один пост"),
    ("Напиши два коротких поста про чай", 2, "два поста"),
    ("write 2 short posts about tea", 2, "2 posts"),
    ("write 2 short posts about tea", 2, "«2 short posts»."),  # wrapping ignored
    ("Write ONE short, punchy post!", 1, "one post"),  # punctuation ignored
])
def test_a_count_quoted_with_words_left_out_stands(message, count, quote):
    plan = PostPlan(brief="tea", count=count, count_explicit=True, count_quote=quote)
    assert _total(message, plan, _turn_tail=AFTER_FIVE) == count


def test_a_count_quoted_from_the_brief_with_words_left_out_stands():
    plan = PostPlan(brief="tea", count=2, count_explicit=True, count_quote="two posts")
    total = _total("ok", plan, **{HANDOFF_BRIEF_KEY: "Write two short posts about tea."})
    assert total == 2


@pytest.mark.parametrize("message, count, quote, extra", [
    # From an earlier turn: its words are not in this message.
    ("write a post about morning walks", 5, "5 posts", {"_turn_tail": AFTER_FIVE}),
    # From a fetched page, not the message.
    ("https://example.com/tea", 7, "7 posts", {"_parsed_content": "Our 7 posts on tea"}),
    # The words are here but out of order.
    ("posts: write one about tea", 1, "one posts", {}),
    # The quoted number is not the count.
    ("write 2 short posts about tea", 4, "2 posts", {}),
])
def test_a_count_not_quoted_from_this_turn_falls_back(message, count, quote, extra):
    plan = PostPlan(brief="tea", count=count, count_explicit=True, count_quote=quote)
    assert _total(message, plan, **extra) == DEFAULT_COUNT


def test_no_count_and_no_history_keeps_the_default():
    assert _total("write posts about tea", PostPlan(brief="tea")) == DEFAULT_COUNT


def test_assistant_brief_count_is_kept():
    plan = PostPlan(brief="tea", count=5, count_explicit=True, count_quote="Five posts")
    total = _total("ok", plan, _turn_tail=AFTER_FIVE, **{HANDOFF_BRIEF_KEY: "Five posts about tea."})
    assert total == 5


def test_own_text_mode_is_untouched():
    plan = PostPlan(brief="t", sub_mode="FORMAT", source_text="My draft. Two posts about tea.")
    assert _total("My draft. Two posts about tea.", plan, _turn_tail=AFTER_THREE) == 1


@pytest.mark.parametrize("message, count, explicit, quote, expected", [
    ("I meant that as a post", 0, False, "", DEFAULT_COUNT),
    ("Make just one post from that", 1, True, "one post", 1),
])
def test_a_source_draft_uses_default_options_unless_a_quantity_was_requested(
    message, count, explicit, quote, expected,
):
    # Script the semantic planner decision; this proves downstream count/source
    # handling, not a live model's interpretation of the correction.
    source = "Why do navigation-app makers still buy maps? I thought maps were solved."
    plan = PostPlan(
        brief="Keep the author's ironic contrast and named example.",
        sub_mode="FROM_TEXT", source_text=source,
        count=count, count_explicit=explicit, count_quote=quote,
    )
    norm = normalize_plan(_state(message, studio_source="idea"), plan)
    assert norm.total_posts == expected
    assert norm.plan.source_text == source


def test_thread_and_selected_recreate_are_untouched():
    thread = PostPlan(brief="t", is_thread=True)
    assert _total("write a 5 posts thread", thread, social_connection_platform="x") == 1
    posts = [{"id": "p1", "post": "old"}]
    recreate = PostPlan(brief="r", count=1, count_explicit=True, archive_first="selected")
    assert _total("redo it as 3 posts", recreate, posts=posts, selected_post_id="p1") == 1


# --- language ----------------------------------------------------------------
# The router reads the command's language (no letter or word list after it);
# a uk/ru read this turn is the posts' language too, so post and reply agree.

def _languages(message, plan=None, turn_language=None, **extra):
    if turn_language is not None:
        extra["_turn_reply_language"] = turn_language
    return normalize_plan(_state(message, **extra), plan or PostPlan(brief="tea")).languages


@pytest.mark.parametrize("locale", ["uk", "en", None])
@pytest.mark.parametrize("router_says, expected", [
    ("Ukrainian", "Ukrainian"), ("Russian", "Russian"), ("uk", "Ukrainian"), ("ru", "Russian"),
])
def test_a_uk_or_ru_command_writes_posts_in_the_routers_language(locale, router_says, expected):
    """en UI: the router said "Ukrainian" ("…") and the writer chose Russian."""
    assert _languages(
        "напиши один пост про чай", turn_language=router_says, _ui_locale=locale
    ) == [expected]


@pytest.mark.parametrize("router_says", ["", "English", "Polish"])
def test_any_other_read_is_left_to_the_writer(router_says):
    assert _languages("напиши один пост про чай", turn_language=router_says) == [None]


def test_a_language_kept_from_an_earlier_turn_does_not_decide_the_posts():
    """A bare link this turn: the reply keeps the last language, the posts the source's."""
    assert _languages("https://example.com/a", turn_language="",
                      _reply_language="Ukrainian") == [None]


def test_explicit_language_wins_over_the_router():
    plan = PostPlan(brief="tea", output_language="Russian", output_language_quote="по-русски")
    assert _languages(
        "напиши один пост про чай по-русски", plan, turn_language="Ukrainian"
    ) == ["Russian"]


def test_session_languages_win_over_the_router():
    assert _languages(
        "напиши один пост про чай", turn_language="Ukrainian", language=[{"name": "English"}],
    ) == ["English"]


async def _router_payload(state):
    events = [ev async for ev in posts_entry_node(FakeCtx(state), None)]
    return next(ev.output for ev in reversed(events) if getattr(ev, "output", None))


@pytest.mark.parametrize("message, locale, hinted", [
    ("напиши один пост про чай", "uk", True),
    ("Сгенерируй три поста про продажи", "uk", True),
    ("write a post about tea", "uk", True),
    ("напиши один пост про чай", "en", False),
    ("напиши один пост про чай", None, False),
])
async def test_the_router_gets_the_ui_language_whenever_the_ui_is_uk(message, locale, hinted):
    state = _state(message, _ui_locale=locale)
    assert ("UI LANGUAGE: Ukrainian" in await _router_payload(state)) is hinted


# --- request -----------------------------------------------------------------

@pytest.mark.parametrize("sent, stored", [
    ("uk", "uk"), ("uk-UA", "uk"), ("EN", "en"), ("", None), ("12", None),
    ("українська", None), (None, None),
])
def test_ui_locale_is_optional_and_never_refuses_a_message(sent, stored):
    body = {"message": "hi"} if sent is None else {"message": "hi", "ui_locale": sent}
    assert SendMessageRequest(**body).ui_locale == stored


# --- visible reply language ---------------------------------------------------

def _reply_language(message, router_says, locale="uk", before=None, quote=""):
    from app.agents.graph.routing import route_mapper
    from app.agents.graph.route_decision import RouteDecision

    state = {"mode": {"slug": "auto"}, "_turn_message": message, "_ui_locale": locale}
    if before:
        state["_reply_language"] = before
    ctx = FakeCtx(state)
    route_mapper(ctx, RouteDecision(intent="CREATE", reply_language=router_says, language_quote=quote))
    return ctx.state["_reply_language"], ctx.state["_turn_reply_language"]


@pytest.mark.parametrize("message, router_says, quote", [
    ("Сгенерируй три поста про продажи", "Russian", "Сгенерируй"),  # Russian with its word (d)
    ("Напиши два пости про каву", "Ukrainian", ""),
    ("напиши один пост про чай", "Ukrainian", ""),
    # The router's read stands even where a letter list once overrode it.
    ("напиши мне пост про кофе", "Ukrainian", ""),
    ("write a post about tea", "English", ""),
    ("napisz post o kawie", "Polish", ""),
])
def test_the_routers_reply_language_stands(message, router_says, quote):
    assert _reply_language(message, router_says, quote=quote) == (router_says, router_says)


def test_a_command_with_no_words_keeps_the_last_reply_language():
    assert _reply_language("https://example.com/a", "", before="Russian") == ("Russian", "")


# --- character limit ---------------------------------------------------
# The same in-order check as the count; the quoted number must still be the limit.

@pytest.mark.parametrize("quote, limit, expected", [
    ("under 200 characters", 200, 200),  # "total" left out of the quote
    ("under 200 characters", 150, 500),  # the quoted number is not the limit
    ("under 280 characters", 280, 500),  # not this turn's words
])
def test_a_char_limit_quote_may_leave_words_out(quote, limit, expected):
    plan = PostPlan(brief="tea", length_counts="post_characters", user_char_limit=limit, char_limit_quote=quote)
    state = _state("write a post about tea, under 200 total characters")
    assert normalize_plan(state, plan).char_limit == expected


# --- the request a question was asked about ---------------------------
# A create turn that ends on a question (no topic, or the facts of an event) keeps
# its User message for the NEXT turn only: the answer's turn may quote it for count,
# destination, limit and language; the archive gate never reads it.

from app.agents.graph.pipeline import dispatch as _dispatch  # noqa: E402
from app.agents.graph.pipeline.authorization import scope_to_selection  # noqa: E402
from app.agents.graph.routing import domain_entry_node  # noqa: E402
from app.agents.shared.turn_quotes import (  # noqa: E402
    ASKED_REQUEST_KEY,
    PENDING_REQUEST_KEY,
    quoted_this_turn,
)
from tests.support.fakes.graph import text_event  # noqa: E402

ASKED = "Write an X post about our new candle scent"
ANSWER = "It's called Ember Fig: smoky fig and cedar, out on Friday"


def _enter(state, message):
    """A new turn: the entry node stashes the message and moves a pending request."""
    ctx = FakeCtx(state, [text_event("user", message)])
    domain_entry_node(ctx, message)
    return ctx.state


@pytest.mark.asyncio
@pytest.mark.parametrize("asking_plan", [
    {"brief": "candle", "needs_topic": True},  # a facts_question no longer asks first: the draft is written
])
async def test_a_question_keeps_the_request_for_the_next_turn_only(asking_plan):
    state = _enter(_state(""), ASKED)
    events = [ev async for ev in _dispatch.create_dispatch_node(FakeCtx(state), asking_plan)]
    assert events[-1].output["created"] == 0
    assert state[PENDING_REQUEST_KEY] == ASKED

    _enter(state, ANSWER)
    assert state[ASKED_REQUEST_KEY] == ASKED and not state[PENDING_REQUEST_KEY]
    plan = PostPlan(brief="Ember Fig", count=1, count_explicit=True, count_quote="an X post",
                    destination_platform="x", destination_quote="an X post")
    norm = normalize_plan(state, plan)
    assert norm.total_posts == 1
    assert state["_turn_destination_platform"] == "x"

    _enter(state, "write two more")
    assert not state[ASKED_REQUEST_KEY]
    plan = PostPlan(brief="candle", count=1, count_explicit=True, count_quote="an X post",
                    destination_platform="x", destination_quote="an X post")
    assert normalize_plan(state, plan).total_posts == DEFAULT_COUNT
    assert state["_turn_destination_platform"] is None


def test_a_turn_with_no_question_leaves_nothing_to_quote():
    state = _enter(_state(""), ASKED)
    _enter(state, ANSWER)
    assert not state[ASKED_REQUEST_KEY]
    plan = PostPlan(brief="Ember Fig", count=1, count_explicit=True, count_quote="an X post")
    assert normalize_plan(state, plan).total_posts == DEFAULT_COUNT


def test_the_asked_request_names_language_and_limit():
    state = _state(ANSWER, **{ASKED_REQUEST_KEY: "Напиши пост англійською, до 200 символів"})
    plan = PostPlan(brief="candle", output_language="English",
                    output_language_quote="англійською",
                    length_counts="post_characters", user_char_limit=200, char_limit_quote="до 200 символів")
    norm = normalize_plan(state, plan)
    assert norm.languages == ["English"]
    assert norm.char_limit == 200


def test_the_archive_gate_reads_this_turns_message_only():
    state = _state(ANSWER, selected_post_id="p1", **{ASKED_REQUEST_KEY: "rewrite both posts"})
    assert not quoted_this_turn(state, "both posts")
    ops = ["p1", "p2"]
    assert scope_to_selection(state, ops, lambda op: op, branch="edit",
                              target_quote="both posts") == ["p1"]


# ---: the current message's own subject; a retry's brief names it -------
# A short, informal body-related statement after posts on another topic was
# planned as "no new request" and the earlier topic written again; a bare
# "again" then got a brief naming no subject, and the writer (who sees only the
# brief) asked for facts. The planner's judgement is a model's: the
# prompt contract is pinned here, never a live model's reading of it.

EARLIER_TOPIC = "write posts about brewing coffee at home"
BLUNT_STATEMENT = "my back hurts every time I sit at my desk for more than an hour lol"
DESTINATION_HEADING = "## destination_platform"


def _rule(heading, next_heading):
    from app.agents.graph.pipeline.planner_prompt import _PLANNER_INSTRUCTION
    return _PLANNER_INSTRUCTION.split(heading, 1)[1].split(next_heading, 1)[0]


def test_the_current_messages_own_subject_is_the_topic_however_blunt():
    rule = _rule("## sub_mode", "## brief")
    assert "The CURRENT User message's own subject is this turn's topic." in rule
    assert "blunt, informal, slangy or" in rule and "body-related statement" in rule
    assert "everyday struggle" in rule and "joke at their own expense" in rule
    assert "Never treat it as off-topic, crude or no request" in " ".join(rule.split())
    assert "never keep an earlier turn's topic or angle instead" in rule


def test_the_brief_names_the_subject_on_a_bare_retry():
    rule = _rule("## brief", DESTINATION_HEADING)
    assert "The writer sees brief, that source and the User message" in " ".join(rule.split())
    assert "brief names the subject itself" in rule
    for retry in ('"again"', '"same again"', '"one more"', '"another one"', '"redo"'):
        assert retry in rule
    assert "latest request in Recent conversation" in rule
    assert 'never only "the same subject as the previous request"' in rule
    # A retry names no subject, but it is not a request for a profile topic.
    needs_topic = _rule("## needs_topic", "## facts_question")
    assert "A bare retry or repeat" in needs_topic and "earlier request's subject" in needs_topic
    assert "the writer sees no conversation" in PostPlan.model_fields["brief"].description


def test_the_existing_count_rules_still_stand():
    count_rule = _rule("## count & count_explicit", "## archive_first")
    assert '"Same again" / "as many" quotes' in count_rule
    assert "repeats the earlier count" in count_rule
    assert '"one more", "another one"' in count_rule
    facts = _rule("## facts_question", "## count & count_explicit")
    assert "Leave empty for general" in facts and "opinions or angles the user provided" in facts


def test_a_bare_again_with_a_restated_brief_keeps_its_count_and_subject():
    brief = ("Write one new post about back pain from long hours at a desk, a light "
             "first-person take, respectful tone, with an angle different from the existing posts.")
    plan = PostPlan(brief=brief, count=1, count_explicit=True, count_quote="again")
    norm = normalize_plan(_state("again"), plan)
    assert norm.total_posts == 1
    assert norm.plan.brief == brief


async def test_the_planner_sees_the_earlier_request_a_retry_restates():
    from app.agents.graph.pipeline.context import link_context_node
    from tests.support.fakes.graph import text_event

    events = [
        text_event("user", EARLIER_TOPIC, invocation_id="inv-1"),
        text_event("posts_wf", "Created!", invocation_id="inv-1"),
        text_event("user", BLUNT_STATEMENT, invocation_id="inv-2"),
        text_event("posts_wf", "Created!", invocation_id="inv-2"),
        text_event("user", "again", invocation_id="inv-3"),
    ]
    state = {**_state("again"), "archived_posts": [], "selected_post_id": None}
    ctx = FakeCtx(state, events, invocation_id="inv-3")
    payload = [event async for event in link_context_node(ctx, None)][0].output
    conversation = payload.split("Recent conversation:\n", 1)[1].split("User message:\n", 1)[0]
    # The latest request comes after the earlier topic, so the planner can
    # restate it in the brief; this turn's "again" is the User message only.
    assert conversation.index(EARLIER_TOPIC) < conversation.index(BLUNT_STATEMENT)
    assert payload.endswith("User message:\nagain")


# --- the user's own words keep their tone; a model name is no content ---
# A first-person post ending in a playful jab at its readers came back softened: the
# brief asked to avoid insults, from the line asking "a respectful tone" for every
# blunt statement. "Recreate post 1 with Grok 4.7" put Grok into the brief as content.


def test_the_users_own_words_keep_their_tone_and_only_create_asks_for_respect():
    rule = " ".join(_rule("## sub_mode", "## brief").split())
    # Round 1 asked it of every CREATE topic: "write a post about Grok 4.7" got "in a
    # respectful tone" and a post about earning respect.
    assert "A CREATE topic written from scratch asks for a respectful tone" not in rule
    assert ("Only when such a blunt or body-related statement becomes a CREATE topic does "
            "brief ask for a respectful tone; no other topic gets a tone the user did not ask for") in rule
    assert '("a post about Grok 4.7" is never "in a respectful tone")' in rule
    assert ("The user's own words (FROM_TEXT, FORMAT) keep their tone, wording and "
            "provocations as written") in rule
    assert "brief never asks to soften, tone down or make them more polite" in rule
    # The intent stands: never off-topic, never an earlier topic.
    assert "never keep an earlier turn's topic or angle instead" in rule
    brief = " ".join(_rule("## brief", DESTINATION_HEADING).split())
    assert "Tone comes from the user's own words" in brief


def test_a_writing_model_named_in_the_message_is_never_brief_content():
    brief = " ".join(_rule("## brief", DESTINATION_HEADING).split())
    assert '"recreate post 1 with Grok 4.7"' in brief
    assert "is the model choice, which code already carries" in brief
    assert "never a topic, fact, comparison or word of brief" in brief
    # "…Use Grok 4.7 as the requested model." was still written into brief.
    assert "brief never names the writing model at all" in brief
    assert '"Use Grok 4.7 as the requested model"' in brief
    assert 'A post ABOUT a model ("a post about Grok 4.7"' in brief


@pytest.mark.parametrize("models, line", [
    ({"name": "Grok 4.7", "slug": "grok", "picked": True},
     "Writer model: Grok 4.7 (picked by the user) — it writes this turn's posts.\n"),
    ({"name": "Claude Sonnet", "slug": "sonnet"},
     "Writer model: Claude Sonnet (the chat's default) — it writes this turn's posts.\n"),
    (None, ""),
])
async def test_the_planner_payload_names_the_writer_model(models, line):
    from app.agents.graph.pipeline.context import link_context_node
    from tests.support.fakes.graph import text_event

    message = "Recreate post 1 with Grok 4.7"
    state = {**_state(message), "archived_posts": [], "selected_post_id": None}
    if models:
        state["models"] = models
    ctx = FakeCtx(state, [text_event("user", message, invocation_id="inv-1")], invocation_id="inv-1")
    payload = [event async for event in link_context_node(ctx, None)][0].output
    config = payload.split("Session config:\n", 1)[1].split("User message:\n", 1)[0]
    if line:
        assert line in config
    else:
        assert "Writer model:" not in payload
