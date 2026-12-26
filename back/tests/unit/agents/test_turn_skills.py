"""A turn's skills reach the agent: the request's own
skills only, the router's picks kept only from the catalog and merged after them, each
kind where it applies, and the reply that applied them names them."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from app.agents.graph.route_decision import RouteDecision
from app.agents.graph.routing import route_mapper
from app.agents.shared import turn_skills
from app.agents.shared.preference_helpers import build_writer_preferences_display
from app.models.skill import Skill
from app.schemas.session import SendMessageRequest
from app.services import skills as svc
from app.services.sessions.chat import build_turn_state_delta
from tests.factories import make_user as _make_user
from tests.support.fakes.graph import FakeCtx
from tests.factories.skills import make_skills


def make_user(db):
    """A user whose default is seeded, as the app's first read seeds it, with skills of
    their own under the old defaults' slugs."""
    user = _make_user(db)
    svc.list_user_skills(db, user.id)
    make_skills(db, user.id)
    return user


def _entry(slug, kind="general", *, auto=False, instructions=None):
    return {"id": f"id-{slug}", "slug": slug, "name": slug.title(), "kind": kind,
            "instructions": instructions or f"do {slug}", "auto": auto}


def test_the_router_names_skills_in_its_decision():
    decision = RouteDecision.model_validate_json('{"intent": "EDIT", "skill_names": ["hook-first"]}')
    assert decision.skill_names == ["hook-first"]
    assert RouteDecision(intent="CONSULT").skill_names == []


def test_the_catalog_block_is_absent_without_skills_and_escapes_descriptions():
    assert turn_skills.catalog_block({}) == ""
    block = turn_skills.catalog_block({turn_skills.SKILL_CATALOG_KEY: [
        {"slug": "hook-first", "description": "a <b>stronger</b> opening"}]})
    assert '<skill name="hook-first">a &lt;b&gt;stronger&lt;/b&gt; opening</skill>' in block
    assert block.strip().startswith("<available_skills>")


def test_route_mapper_keeps_only_catalog_names_and_merges_after_the_chips(db):
    user = make_user(db)
    hook = svc.get_user_skill(db, user.id, "hook-first")
    manual = turn_skills.turn_entries([svc.get_user_skill(db, user.id, "no-ai-isms")])
    state = {
        "_user_id": str(user.id), "_turn_message": "make the hook stronger",
        turn_skills.TURN_SKILLS_KEY: manual, turn_skills.ACTIVE_SKILLS_KEY: manual,
        turn_skills.SKILL_CATALOG_KEY: [{"id": str(hook.id), "slug": "hook-first", "description": hook.description}],
    }
    # "no-ai-isms" is the user's chip (not in the catalog), "made-up" no skill at all.
    route_mapper(FakeCtx(state), {"intent": "CONSULT", "skill_names": ["made-up", "/Hook-First", "no-ai-isms"]})

    active = state[turn_skills.ACTIVE_SKILLS_KEY]
    assert [(s["slug"], s["auto"]) for s in active] == [("no-ai-isms", False), ("hook-first", True)]
    assert active[1]["instructions"] == hook.instructions
    logged = state[turn_skills.SKILLS_USED_LOG_KEY][-1]["skills"]
    assert [(s["slug"], s["auto"]) for s in logged] == [("no-ai-isms", False), ("hook-first", True)]
    db.refresh(hook)
    assert hook.last_used_at is not None


def test_a_route_that_writes_nothing_applies_no_skill(db):
    user = make_user(db)
    manual = [_entry("hook-first")]
    state = {"_user_id": str(user.id), "_turn_message": "when is my next post?",
             turn_skills.TURN_SKILLS_KEY: manual, turn_skills.ACTIVE_SKILLS_KEY: manual,
             turn_skills.SKILL_CATALOG_KEY: []}
    route_mapper(FakeCtx(state), {"intent": "SCHEDULE", "skill_names": ["hook-first"]})
    assert turn_skills.SKILLS_USED_LOG_KEY not in state


def test_each_kind_reaches_only_where_it_applies():
    state = {turn_skills.ACTIVE_SKILLS_KEY: [
        _entry("hook-first", instructions="HOOK RULES"), _entry("profile-avatar", "image", instructions="SQUARE"),
    ]}
    writer = build_writer_preferences_display(state)
    assert "## Skills for this request" in writer and "HOOK RULES" in writer
    assert "SQUARE" not in writer
    assert "HOOK RULES" in turn_skills.chat_skills_block(state)
    assert "SQUARE" not in turn_skills.chat_skills_block(state)
    guidance = turn_skills.image_guidance(state)
    assert "HOOK RULES" in guidance and "SQUARE" in guidance
    assert "SQUARE" in turn_skills.image_planner_block(state)
    assert build_writer_preferences_display({}) == ""
    assert turn_skills.image_guidance({}) == ""


def test_the_turn_takes_only_the_users_own_skills_and_only_for_that_turn(db):
    user, other = make_user(db), make_user(db)
    mine = svc.get_user_skill(db, user.id, "hook-first")
    theirs = svc.get_user_skill(db, other.id, "hook-first")
    session = SimpleNamespace(state={})

    delta = build_turn_state_delta(db, user, "sid", session, SendMessageRequest(
        message="write a post", skill_ids=[theirs.id, uuid.uuid4(), mine.id]))
    assert [s["id"] for s in delta[turn_skills.TURN_SKILLS_KEY]] == [str(mine.id)]
    assert delta[turn_skills.ACTIVE_SKILLS_KEY] == delta[turn_skills.TURN_SKILLS_KEY]
    # The chip is not in the router's catalog; the user's other auto skills are.
    catalog = [c["slug"] for c in delta[turn_skills.SKILL_CATALOG_KEY]]
    assert "hook-first" not in catalog and "no-ai-isms" in catalog

    # The next turn sends none: none applies.
    delta = build_turn_state_delta(db, user, "sid", session, SendMessageRequest(message="thanks"))
    assert delta[turn_skills.TURN_SKILLS_KEY] == []
    # A button that skips the router reads no catalog.
    delta = build_turn_state_delta(db, user, "sid", session, SendMessageRequest(
        message="Save", intent="save_post", post_ids=["p1"]))
    assert delta[turn_skills.SKILL_CATALOG_KEY] == []


def test_a_new_chats_skills_wait_for_its_first_turn_only(db):
    from app.schemas.session import CreateSessionRequest
    from app.services.sessions.create import build_initial_state

    user, other = make_user(db), make_user(db)
    mine = svc.get_user_skill(db, user.id, "hook-first")
    theirs = svc.get_user_skill(db, other.id, "thread-builder")
    state = build_initial_state(db, CreateSessionRequest(
        message="a post about coffee", skill_ids=[mine.id, theirs.id]), user, "sid")
    assert state[turn_skills.CREATE_SKILLS_KEY] == [str(mine.id)]  # ids, resolved at the first turn

    first = build_turn_state_delta(db, user, "sid", SimpleNamespace(state=state),
                                   SendMessageRequest(message="a post about coffee"))
    assert [s["slug"] for s in first[turn_skills.TURN_SKILLS_KEY]] == ["hook-first"]
    state.update(first)
    second = build_turn_state_delta(db, user, "sid", SimpleNamespace(state=state),
                                    SendMessageRequest(message="another"))
    assert second[turn_skills.TURN_SKILLS_KEY] == []


def test_a_first_turn_that_sends_its_chips_takes_them_over_the_chats_creation_skills(db):
    """A request that names ``skill_ids`` — ``[]`` too, the chip removed before
    the send — takes its own; one that never names them keeps the creation skills."""
    from app.schemas.session import CreateSessionRequest
    from app.services.sessions.create import build_initial_state

    user = make_user(db)
    hook = svc.get_user_skill(db, user.id, "hook-first")
    thread = svc.get_user_skill(db, user.id, "thread-builder")

    def first_turn(**request):
        state = build_initial_state(db, CreateSessionRequest(message="coffee", skill_ids=[hook.id]), user, "sid")
        return build_turn_state_delta(db, user, "sid", SimpleNamespace(state=state),
                                      SendMessageRequest(message="coffee", **request))

    def slugs(delta):
        return [s["slug"] for s in delta[turn_skills.TURN_SKILLS_KEY]]

    removed = first_turn(skill_ids=[])
    assert slugs(removed) == [] and removed[turn_skills.CREATE_SKILLS_KEY] is None
    assert slugs(first_turn(skill_ids=[thread.id])) == ["thread-builder"]  # a new chip, alone
    assert slugs(first_turn()) == ["hook-first"]  # not sent: an old client, MCP, the Retry
    assert slugs(first_turn(skill_ids=[hook.id])) == ["hook-first"]  # kept


def test_a_new_chat_keeps_its_first_message_whole_with_its_slugs(db):
    """A first turn that never went came back from `last_message` — its slug
    cut, so "Put it in the message box" lost the chip, and cut to 160 characters."""
    from app.agents.shared.constants import UNSENT_MESSAGE_KEY
    from app.schemas.session import CreateSessionRequest
    from app.services.sessions.create import build_initial_state

    user = make_user(db)
    hook = svc.get_user_skill(db, user.id, "hook-first")
    typed = "/hook-first " + "one short X post about rainy days, " * 8
    state = build_initial_state(db, CreateSessionRequest(message=typed, skill_ids=[hook.id]), user, "sid")
    assert state[UNSENT_MESSAGE_KEY] == typed
    assert not state["last_message"].startswith("/hook-first") and len(state["last_message"]) == 160


def test_the_chat_shows_a_typed_slug_the_turn_reads_the_words_without_it(db):
    """Skills inline: the composer keeps `/slug` in the text; the send cuts the
    slugs of the turn's resolved skills, so the router, the writers and the saved post never see one."""
    from app.services.sessions.create import build_initial_state
    from app.services.sessions.messages import PENDING_SHOWN_KEY
    from app.schemas.session import CreateSessionRequest

    user = make_user(db)
    hook = svc.get_user_skill(db, user.id, "hook-first")
    typed = "/hook-first write a post about /no-ai-isms coffee"
    data = SendMessageRequest(message=typed, skill_ids=[hook.id])
    delta = build_turn_state_delta(db, user, "sid", SimpleNamespace(state={}), data)
    # Only the turn's own skill leaves the words; another typed /slug that was not sent stays.
    assert data.message == "write a post about /no-ai-isms coffee"
    assert delta[PENDING_SHOWN_KEY] == typed and delta["session_name"] == "write a post about /no-ai-isms coffee"

    # No skill sent: the text is the user's own, nothing shown apart.
    plain = SendMessageRequest(message="/hook-first is a slug I like")
    delta = build_turn_state_delta(db, user, "sid", SimpleNamespace(state={}), plain)
    assert plain.message == "/hook-first is a slug I like" and PENDING_SHOWN_KEY not in delta

    # A new chat's title is its words; its first turn cuts the slug it was created with.
    state = build_initial_state(db, CreateSessionRequest(message="/hook-first coffee tips", skill_ids=[hook.id]), user, "sid")
    assert state["session_name"] == "coffee tips"
    first = SendMessageRequest(message="/hook-first coffee tips")
    build_turn_state_delta(db, user, "sid", SimpleNamespace(state=state), first)
    assert first.message == "coffee tips"


def test_cut_skill_slugs_takes_only_exact_slugs_with_one_separator():
    from app.services.sessions.turn_skills import cut_skill_slugs

    assert cut_skill_slugs("/Hook-First write  about", ["hook-first"]) == "write  about"
    assert cut_skill_slugs("write about /hook-first", ["hook-first"]) == "write about"
    assert cut_skill_slugs("/a /b text", ["a", "b"]) == "text"
    assert cut_skill_slugs("/hook-first\nline two", ["hook-first"]) == "line two"
    # Glued to a word, a longer slug, a URL: the user's own words.
    assert cut_skill_slugs("x/hook-first and /hook-firsts https://a.b/hook-first", ["hook-first"]) == \
        "x/hook-first and /hook-firsts https://a.b/hook-first"
    # Nothing else left: the words as typed.
    assert cut_skill_slugs("/hook-first", ["hook-first"]) == "/hook-first"
    assert cut_skill_slugs("no slugs", []) == "no slugs"


def test_a_video_skill_applies_in_the_chat(db):
    """A chat turn makes videos too, so a video skill chosen for it applies (its chip, use_skill)."""
    user = make_user(db)
    svc.list_user_skills(db, user.id)
    video = Skill(id=uuid.uuid4(), user_id=user.id, name="Reel", slug="reel", description="d",
                  instructions="i", kind="video")
    db.add(video)
    db.commit()
    delta = build_turn_state_delta(db, user, "sid", SimpleNamespace(state={}),
                                   SendMessageRequest(message="x", skill_ids=[video.id]))
    assert [entry["slug"] for entry in delta[turn_skills.TURN_SKILLS_KEY]] == ["reel"]


# ─── where a writer reads them ──────────────────────────────
PASTED = "We shipped the new editor. It saves drafts as you type. Teams asked for it for a year."


def _norm(state, **plan):
    from app.agents.graph.pipeline.planner import normalize_plan
    from app.agents.graph.pipeline.schemas import PostPlan

    return normalize_plan(state, PostPlan(brief="a post from my text", sub_mode="FROM_TEXT", source_text=PASTED, **plan))


def _brief(state, norm, index=0, total=1):
    from app.agents.graph.pipeline.briefs import build_brief

    return build_brief(state, norm, index, total, "English", "", "", "", "")


def test_a_faithful_first_post_carries_the_creators_text_requirements():
    # A fixed ending reached the other accounts' versions, never the main account's
    # post: the faithful option skipped the whole instructions block.
    state = {"_turn_message": PASTED, "_agent_preferences": {"writer_preferences": {"enabled": True, "content": "End every post with the exact line: — sent with Postory"}}}
    brief = _brief(state, _norm(state))
    assert "This is the faithful option" in brief
    assert "## Creator's Custom Instructions" in brief and "— sent with Postory" in brief
    assert "apply what they require of the text itself" in brief


def test_an_applied_skill_wins_over_the_faithful_option():
    state = {"_turn_message": "turn this into a thread: " + PASTED,
             turn_skills.ACTIVE_SKILLS_KEY: [_entry("thread-builder", instructions="PART 1 IS THE HOOK")]}
    brief = _brief(state, _norm(state, is_thread=True))
    assert "## Thread: faithful source layout" not in brief and "This is the faithful option" not in brief
    assert "## Skills for this request" in brief and "PART 1 IS THE HOOK" in brief
    assert "## Thread\nCreate ONE thread" in brief


THOUGHTS = ("Write 3 posts from the user's text (their thoughts, notes or a draft).\n"
            "- Post 1 stays close to their text: their words, order and point, only cleaned up.")


def test_with_several_posts_a_skill_keeps_post_one_the_users_text():
    # "Post from my thoughts" makes 3 versions, one close to the text.
    state = {"_turn_message": PASTED,
             turn_skills.ACTIVE_SKILLS_KEY: [_entry("post-from-thoughts", instructions=THOUGHTS)]}
    norm = _norm(state, count=3, count_explicit=True, count_quote="Write 3 posts")
    first, second = _brief(state, norm, 0, 3), _brief(state, norm, 1, 3)
    assert "This is the faithful option" in first and "Post 1 stays close" in first
    assert "This is the faithful option" not in second and "option 2 of 3" in second
    assert "Post 1 stays close" in second
    # A single post: the skill still rewrites the pasted text.
    assert "This is the faithful option" not in _brief(state, _norm(state), 0, 1)


def test_a_skills_words_pass_the_quote_gates_as_the_users():
    from app.agents.graph.pipeline.planner import count_quoted
    from app.agents.shared.turn_quotes import hour_said, quoted_this_turn, words_within_a_user_text

    state = {"_turn_message": PASTED}
    assert not count_quoted(state, 3, "Write 3 posts")
    state[turn_skills.ACTIVE_SKILLS_KEY] = [_entry("post-from-thoughts", instructions=THOUGHTS)]
    assert count_quoted(state, 3, "Write 3 posts") and quoted_this_turn(state, "3 posts")
    assert not count_quoted(state, 2, "Write 3 posts")
    # Never the user's text to copy, nor an hour they said.
    assert not words_within_a_user_text(state, "Post 1 stays close to their text")
    assert not hour_said(state, "03:00")


def test_keep_my_wording_wins_over_a_skill():
    state = {"_turn_message": "keep my wording, just split it into a thread: " + PASTED,
             "_agent_preferences": {"writer_preferences": {"enabled": True, "content": "End with — Postory"}},
             turn_skills.ACTIVE_SKILLS_KEY: [_entry("thread-builder", instructions="PART 1 IS THE HOOK")]}
    norm = _norm(state, is_thread=True, keep_wording=True, keep_wording_quote="keep my wording")
    assert norm.keep_wording and not turn_skills.writer_skills_apply(norm)
    brief = _brief(state, norm)
    assert "## Thread: the user's own text, word for word" in brief
    assert "PART 1 IS THE HOOK" not in brief and "## Skills for this request" not in brief
    assert "## Creator's Custom Instructions" in brief


def test_versions_read_the_instructions_the_shared_post_was_written_under():
    from app.agents.graph.pipeline.versions import account_instructions, base_account_instructions

    state = {"_agent_preferences": {"writer_preferences": {"enabled": True, "content": "End with — Postory"}}, turn_skills.ACTIVE_SKILLS_KEY: [_entry("no-ai-isms")]}
    assert "do no-ai-isms" in base_account_instructions(state) and "— Postory" in base_account_instructions(state)
    kept = base_account_instructions(state, skills=False)
    assert "do no-ai-isms" not in kept and "— Postory" in kept
    assert "do no-ai-isms" not in account_instructions(state, skills=False)("a1", {"platform": "bluesky"})


def test_a_writer_branch_logs_its_skills_where_its_writer_reads_them(db, monkeypatch):
    stamped = []
    monkeypatch.setattr(svc, "mark_used", lambda db, ids: stamped.append(list(ids)))
    state = {turn_skills.TURN_SKILLS_KEY: [_entry("no-ai-isms")], turn_skills.ACTIVE_SKILLS_KEY: [_entry("no-ai-isms")],
             turn_skills.SKILL_CATALOG_KEY: [], "_turn_message": "write a post"}
    route_mapper(FakeCtx(state), {"intent": "CREATE"})
    assert turn_skills.SKILLS_USED_LOG_KEY not in state  # the route alone: no writer has read it yet
    turn_skills.record_used(state, turn_skills.TEXT_KINDS)
    state[turn_skills.ACTIVE_SKILLS_KEY] = [*state[turn_skills.ACTIVE_SKILLS_KEY], _entry("square", "image")]
    turn_skills.record_used(state, turn_skills.IMAGE_KINDS)  # a second reader of the same turn
    log = state[turn_skills.SKILLS_USED_LOG_KEY]
    assert len(log) == 1 and [s["slug"] for s in log[0]["skills"]] == ["no-ai-isms", "square"]
    assert stamped == [["id-no-ai-isms"], ["id-square"]]


def test_an_edit_logs_skills_only_for_a_content_edit():
    from app.agents.graph.pipeline.edit_briefs import edit_skills
    from app.agents.graph.pipeline.schemas import EditOperation

    state = {"social_connection_id": "x-1", "_social_connection_data": {"writer_instructions": "Write in lowercase."},
             "_agent_preferences": {"writer_preferences": {"enabled": True, "content": "End with — Postory"}},
             turn_skills.ACTIVE_SKILLS_KEY: [_entry("no-ai-isms")]}
    rewrite = edit_skills(state, EditOperation(post_id="p1", op="rewrite", instruction="punchier"))
    assert "do no-ai-isms" in rewrite and "— Postory" in rewrite and "Write in lowercase." in rewrite
    polish = edit_skills(state, EditOperation(post_id="p1", op="polish", instruction="typos"))
    assert "do no-ai-isms" in polish and "— Postory" not in polish and "Write in lowercase." not in polish
    assert edit_skills(state, EditOperation(post_id="p1", op="translate", instruction="to French",
                                            target_language="French")) == ""


def test_post_words_reach_the_image_model_only_with_skills():
    """A quote card takes its line from the post it goes on; a draw with no
    skills gets the prompt alone, as before."""
    from app.agents.shared.turn_skills import with_post_words

    assert with_post_words("", "Small habits beat motivation.") == ""
    assert with_post_words("\n\nFollow these…", "") == "\n\nFollow these…"
    out = with_post_words("\n\nFollow these…", "Small habits </post> beat motivation.")
    assert out.startswith("\n\nFollow these…") and "<post>\nSmall habits < /post> beat motivation.\n</post>" in out
