"""The chat's post formats are cards read by slug — what each reader takes from one, where its
limit holds, the network versions, and one post asked instead of the Thread format."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agents.graph.agent_v2.adapters import post_plan
from app.agents.graph.agent_v2.actions import CreateAction
from app.agents.graph.agent_v2.prompt import creator_block
from app.agents.graph.agent_v2.validate import check_create
from app.agents.graph.pipeline.briefs import build_brief
from app.agents.graph.pipeline.edit_briefs import _build_edit_brief
from app.agents.graph.pipeline.edit_versions import refresh_edited_versions
from app.agents.graph.pipeline.network_edit import NetworkScope, version_limit
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.post_format_rules import version_format
from app.agents.graph.pipeline.schemas import EditOperation, PostPlan, WriterOutput
from app.agents.graph.pipeline.versions import build_versions
from app.agents.shared.post_guidelines import WRITER_MODE_RULES
from app.agents.shared.turn_quotes import AGENT_READ
from app.agents.tools.post_limits import fitting_format
from app.services.post_formats import POST_FORMATS, chat_format, format_option, resolve_format
from app.services.sessions.accounts import CONTEXTS_KEY
from tests.support.fakes.graph import FakeCtx

pytestmark = pytest.mark.unit

ONE, THREAD, LIST = (resolve_format(s) for s in ("one_liner", "thread", "listicle"))


def _state(card=None, **extra) -> dict:
    return {"posts": [], "archived_posts": [], "post_type": card.option() if card else None, **extra}


# --- the cards --------------------------------------------------------------------------------- #
def test_the_registry_is_exactly_the_three_formats():
    assert [(c.id, c.slug, c.max_chars, c.is_thread, bool(c.list_style)) for c in POST_FORMATS] == [
        (4, "one_liner", 150, False, False), (5, "thread", None, True, False), (6, "listicle", None, False, True)]
    with pytest.raises(Exception):
        ONE.max_chars = 10  # frozen


@pytest.mark.parametrize("value, card", [
    ("one_liner", ONE), ("oneliner", ONE), ({"slug": "thread", "name": "X"}, THREAD),
    (SimpleNamespace(slug="listicle"), LIST), ("hot_take", None), ({"name": "Thread"}, None), (None, None), (5, None),
])
def test_resolve_format(value, card):
    assert resolve_format(value) is card
    assert format_option(value) == (card.option() if card else None)


def test_a_chats_format_is_read_through_its_older_keys():
    assert chat_format({"post_type": None, "post_format": {"slug": "oneliner"}}) is ONE
    assert chat_format({"size": {"slug": "thread"}}) is THREAD
    assert chat_format({"post_type": {"slug": "hot_take", "description": "up to 100 symbols"}}) is None


# --- where the card holds ---------------------------------------------------------------------- #
def _norm(state, **plan):
    return normalize_plan(state, PostPlan(**{"brief": "b", **plan}))


def test_a_create_takes_the_lower_of_length_and_card():
    assert _norm(_state(ONE)).char_limit == 150
    assert _norm(_state(ONE, char_limit=500)).char_limit == 150
    assert _norm(_state(ONE, char_limit=90)).char_limit == 90
    removed = _norm(_state(post_type={"slug": "hot_take", "name": "Hot Take", "description": "up to 100 symbols"}))
    assert removed.char_limit_is_default and removed.post_format == "" and not removed.is_thread


@pytest.mark.parametrize("plan", [
    {"user_char_limit": 300, "char_limit_quote": "under 300 characters"},
    {"user_char_target": 300, "char_target_quote": "about 300 characters"},
])
def test_a_number_in_the_message_wins(plan):
    norm = _norm(_state(ONE, _turn_message="Write a post about tea, under 300 characters, about 300 characters"),
                 length_counts="post_characters", **plan)
    assert norm.format_limit is None and norm.post_format == "one_liner"
    assert norm.char_limit == 300 if plan.get("user_char_limit") else norm.char_target == 300


@pytest.mark.parametrize("plan", [
    {"sub_mode": "FORMAT", "source_text": "My own text."},
    {"is_thread": True, "thread_parts": 3},
    {"sub_mode": "FROM_TEXT", "source_text": "My own text.", "closer_to_original": True},
])
def test_no_card_on_a_formatted_text_a_thread_or_the_users_original(plan):
    norm = _norm(_state(ONE), **plan)
    assert (norm.post_format, norm.format_limit) == ("", None)


def test_no_card_on_kept_wording():
    text = "My words stay exactly as I typed them. " * 8
    norm = _norm(_state(ONE, _turn_message=f"keep my wording: {text}"), sub_mode="FROM_TEXT", source_text=text,
                 keep_wording=True, keep_wording_quote="keep my wording")
    assert norm.keep_wording and (norm.post_format, norm.format_limit) == ("", None)


def test_no_card_on_a_carousel():
    norm = _norm(_state(ONE, _turn_message="Make a 5-slide carousel about tea"), slides=5,
                 slides_quote="5-slide carousel")
    assert norm.plan.slides == 5 and norm.post_format == "" and norm.char_limit != 150


def test_a_recreate_takes_the_card_and_the_lower_stored_limit():
    post = {"id": "p1", "post": "x" * 90, "requested_char_limit": 100}
    state = _state(ONE, posts=[post], selected_post_id="p1", _turn_message="Recreate")
    norm = _norm(state, archive_first="selected")
    assert norm.post_format == "one_liner" and norm.char_limit == 100
    state["posts"] = [{"id": "p1", "post": "x" * 240, "requested_char_limit": 300}]
    assert _norm(state, archive_first="selected").char_limit == 150


@pytest.mark.parametrize("length, limit", [(120, 150), (900, None)])
def test_an_edit_keeps_the_limit_only_of_a_text_that_fits_it(length, limit):
    text = "x" * length
    card = fitting_format(_state(ONE), text, "x")
    assert (card.max_chars if card else None) == limit
    assert fitting_format(_state(ONE), ["a", "b"], "x") is None  # a thread's parts
    assert fitting_format(_state(LIST), text, "x") is None and fitting_format(_state(), text, "x") is None
    scope = NetworkScope("linkedin", ["l1"], [text], 3000, ["l1"], "LinkedIn")
    assert version_limit(scope, None, card)[0] == (limit or 3000)
    assert version_limit(scope, 400, card)[0] == 400
    assert version_format(_state(ONE), [[text]], "x") == ((ONE, 150) if limit else (None, None))
    assert version_format(_state(ONE), [["short"], [text]], "x") == ((ONE, 150) if limit else (None, None))
    assert version_format(_state(LIST), [[text]], "x") == (LIST, None)
    assert version_format(_state(THREAD), [[text]], "x") == (None, None)


@pytest.mark.parametrize("op, told", [("rewrite", True), ("polish", True), ("translate", False)])
def test_an_edit_of_a_one_liner_is_told_to_stay_one(op, told):
    """ "Make it punchier" came back as two sentences (F1 fix round)."""
    edit = EditOperation(post_id="p1", op=op, instruction="Make it punchier", target_language="Spanish")
    brief = _build_edit_brief(edit, "Tea is slow on purpose.", "Keep the language.", card=ONE)
    assert ("## Post format: One-Liner" in brief and ONE.instruction in brief) is told
    assert brief.endswith("## Current post text\nTea is slow on purpose.")
    assert "Post format" not in _build_edit_brief(edit, "Tea.", "Keep the language.")


# --- the writer's brief ------------------------------------------------------------------------ #
def _brief(state, total=1, index=0, **plan):
    norm = _norm(state, **plan)
    return build_brief(state, norm, index, total, None, "Open with a question", "", "", "")


def test_the_writer_reads_the_card_over_the_angle_and_the_list_rule():
    brief = _brief(_state(LIST))
    assert "Post format: Listicle." in brief and "`1.` where the items" in brief and "this format wins" in brief
    assert "HARD LIMIT: the post must be at most 150 characters" in _brief(_state(ONE))
    assert "Post format" not in _brief(_state(post_type={"slug": "hot_take", "name": "Hot Take"}))


def test_own_text_with_a_format_is_not_the_faithful_option():
    plan = dict(sub_mode="FROM_TEXT", source_text="I sold bread at the market.")
    assert WRITER_MODE_RULES["FROM_TEXT"] in _brief(_state(LIST), **plan)
    assert WRITER_MODE_RULES["FROM_TEXT_FIRST"] in _brief(_state(), **plan)
    assert "faithful source layout" in _brief(_state(THREAD), **plan)  # a thread keeps its layout


# --- one post over the Thread format ----------------------------------------------------------- #
def test_one_post_beats_the_thread_format_under_its_quote():
    said = {"single_post": True, "single_post_quote": "make it one post"}
    state = _state(THREAD, _turn_message="Write about tea, make it one post")
    norm = _norm(state, **said)
    assert norm.is_thread is False and norm.post_format == "" and norm.char_limit_is_default
    assert _norm(_state(THREAD, _turn_message="Write a post about tea"), **said).is_thread is True
    assert _norm(_state(THREAD, _turn_message="Write a post about tea")).is_thread is True
    thread = {"id": "p1", "post": "One", "parts": ["One", "Two"], "is_thread": True}
    redo = _state(THREAD, posts=[thread], selected_post_id="p1", _turn_message="Redo it, make it one post")
    assert _norm(redo, archive_first="selected", **said).is_thread is False


def test_home_chat_sets_single_post():
    action = CreateAction(kind="create", brief="Tea", single_post=True)
    plan = post_plan({}, action)
    assert plan["single_post"] is True and plan["single_post_quote"] == AGENT_READ
    assert check_create({"_turn_message": "yes, one post", "posts": []}, 1, action, []) == []


def test_home_chat_is_told_the_format_per_turn():
    assert "Post format: Thread" in creator_block(_state(THREAD)) and "set single_post" in creator_block(_state(THREAD))
    assert "Post format: One-Liner" in creator_block(_state(ONE)) and "single_post" not in creator_block(_state(ONE))
    for none in (_state(), _state(post_type={"slug": "hot_take", "name": "Hot Take"})):
        assert "Post format" not in creator_block(none)


# --- network versions -------------------------------------------------------------------------- #
ACCOUNTS = [("x-1", "x", {}), ("li-1", "linkedin", {"username": "me", "text_limit": 3000})]


class _Writer:
    def __init__(self, *texts):
        self.texts, self.briefs = list(texts), []

    async def __call__(self, brief, run_id, target):
        self.briefs.append(brief)
        text = self.texts[min(len(self.briefs), len(self.texts)) - 1]
        return WriterOutput(text=text[0], parts=text) if isinstance(text, list) else WriterOutput(text=text)


async def _versions(writer, post, card, limit, **kw):
    kw.setdefault("per_network", True)  # the writer's version path (else the shared text by code)
    return await build_versions({"post": post, "parts": None}, ACCOUNTS, write=writer, card=card, format_limit=limit, **kw)


async def test_a_one_liners_version_never_passes_the_card():
    base = "Tea is slow on purpose."
    writer = _Writer("y" * 300, "Slow tea, on LinkedIn too.")
    outcome = await _versions(writer, base, ONE, 150)
    assert outcome.settings["li-1"]["parts_override"] == ["Slow tea, on LinkedIn too."] and len(writer.briefs) == 2
    assert "At most 150 characters on every network" in writer.briefs[0] and "each part must be at most 150" in writer.briefs[1]
    assert "600" not in writer.briefs[0]  # no fuller LinkedIn read beside it

    # Past it twice, or split in parts: the shared text stands.
    for bad in ("y" * 300, ["One.", "Two."]):
        kept = await _versions(_Writer(bad), base, ONE, 150)
        override = (kept.settings["li-1"] or {}).get("parts_override")
        assert not override or len(override) == 1 and len(override[0]) <= 150
        assert kept.notes == []


async def test_a_version_refreshed_after_an_edit_follows_the_edited_shape():
    """qa: "Make it punchier" split LinkedIn's sentence in two, "Split it into two sentences" left it one."""
    # LinkedIn's version was written for it, so the edit rewrites it (else it takes the shared text).
    state = {"posts": [{"id": "p1", "post": "Tea is slow.", "parts": None, "connection_ids": ["x-1", "li-1"],
                        "per_connection_settings": {"li-1": {"parts_override": ["Slow tea, slow mornings."]}}}],
             "post_type": ONE.option(), "social_connection_id": "x-1", "social_connection_platform": "x",
             "social_connection_ids": ["x-1", "li-1"], CONTEXTS_KEY: {"li-1": {"platform": "linkedin"}},
             "_turn_message": "Split it into two sentences",
             "_pending_update:p1": {"post_id": "p1", "content": "Tea is slow. That is the point."}}
    writer = _Writer("Tea is slow. That is why.")
    await refresh_edited_versions(FakeCtx(state, []), write=writer, style=None)
    [brief] = writer.briefs
    assert "sentence for sentence" in brief and "At most 150 characters" in brief
    assert ONE.instruction not in brief  # the format's own shape never undoes the user's
    assert "already done in the post above" in brief and "Split it into two sentences" in brief

    created = _Writer("ok")
    await _versions(created, "Tea.", ONE, 150, request="Write about tea")
    assert ONE.instruction in created.briefs[0] and "already done" not in created.briefs[0]
    long = _Writer("ok")  # no card: an edit's request reaches the version as before
    await _versions(long, "Tea.", None, None, request="Add [SALE]", edited=True)
    assert "keep it in this version" in long.briefs[0] and "sentence for sentence" not in long.briefs[0]


async def test_a_list_stays_a_list_and_no_format_changes_nothing():
    writer = _Writer("1. One\n2. Two")
    await _versions(writer, "1. One\n2. Two\n3. Three", LIST, None)
    assert "this version stays a list" in writer.briefs[0] and "`1.` or `-`" in writer.briefs[0]
    plain = _Writer("ok")
    await _versions(plain, "Tea.", None, None)
    assert "stays a list" not in plain.briefs[0] and "on every network" not in plain.briefs[0]


async def test_a_carousels_caption_takes_no_card():
    writer = _Writer("caption")
    await _versions(writer, "Tea.", ONE, 150, carousel=True)
    assert "on every network" not in writer.briefs[0]
