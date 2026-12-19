"""Posts domain sub-workflow: classify + the create/edit/thread/manage/schedule/image pipelines.

A per-domain sub-workflow nested under the root domain dispatcher
(workflow.build_root_workflow). ``posts_entry`` builds the intent_router payload
from the turn message/tail stashed by domain_entry_node; the classifier +
route_mapper then dispatch to the branch pipelines. Formatting the user's own
pasted text is handled by the auto CREATE pipeline (planner sub_mode=FORMAT), not
a dedicated session mode.

Conversation has two arms, picked by the session's ``studio_source``:
- ``CONSULT`` (idea / link / draft) -> ``consult_source`` -> ``studio_reply``, tool-less
  and terminal (``consult_source``: the chat's read source brought up to date).
- ``ASSIST`` (agent / assist / legacy) -> ``assist_source`` -> ``consultant`` with web /
  KB / post history and the ``hand_off_to_writer`` tool; ``handoff_map`` runs after its
  reply and, when a brief was left in state, routes the same turn into the CREATE
  pipeline (``assist_source``: the message's link read, so the consultant answers from
  it and the link node reuses it ).
"""

import asyncio
import logging
from typing import Any, Optional

from google.adk import Workflow
from google.adk.agents.context import Context
from google.adk.events import Event
from google.adk.workflow import DEFAULT_ROUTE, FunctionNode

from app.agents.graph.consultant import create_consultant_agent
from app.agents.graph.finalize import create_finalize_node, edit_finalize_node
from app.agents.graph.manage_finalize import manage_finalize_node
from app.agents.graph.pipeline.account_check import ACCOUNT_CHECK_NODE, account_check_node
from app.agents.graph.pipeline.account_language import start_account_language
from app.agents.graph.pipeline.assist_source import assist_source_node
from app.agents.graph.pipeline.chat_photos import chat_photos_node
from app.agents.graph.pipeline.chat_source import chat_source_node
from app.agents.graph.pipeline.image_draw import draw_node
from app.agents.graph.pipeline.image_planner import (
    IMAGE_DONE_ROUTE, create_image_planner, image_context_node, image_done_node, image_offers_node,
)
from app.agents.graph.pipeline.image_run import IMAGE_RUN_ROUTE, image_run_node
from app.agents.graph.pipeline.reply_send import REPLY_SEND_ROUTE, reply_send_node
from app.agents.graph.format_post import FORMAT_ROUTE, format_post_node
from app.agents.graph import skill_format
from app.agents.graph.pipeline.photo_notes import photos_router_lines
from app.agents.graph.pipeline.context import link_context_node
from app.agents.graph.pipeline.link_prefetch import cancel_link_prefetch, start_link_prefetch
from app.agents.graph.pipeline.source_request import start_source_request, source_request_block
from app.agents.graph.progress import progress_event
from app.services.chat_attachments.registry import this_turn_photos_line
from app.agents.graph.pipeline.create_place import create_place_node
from app.agents.graph.pipeline.dispatch import create_dispatch_node
from app.agents.graph.studio_reply import create_studio_reply_agent
from app.agents.graph.pipeline.edits import edit_context_node, edit_dispatch_node
from app.agents.graph.pipeline.edit_plan_resolution import create_edit_planner
from app.agents.graph.pipeline.archived_refs import follows_archive_reply
from app.agents.graph.pipeline.authorization import button_intent
from app.agents.graph.pipeline.regeneration import batch_block
from app.agents.graph.pipeline.archive_offer import archive_confirmed_node
from app.agents.graph.pipeline.manage import (
    create_manage_planner,
    manage_apply_node,
)
from app.agents.graph.pipeline.manage import manage_context as manage_context_fn
from app.agents.graph.pipeline.planner import create_post_planner
from app.agents.graph.pipeline.schedule import (
    button_intent_of,
    create_schedule_planner,
    publish_confirmed_node,
    schedule_apply_node,
    schedule_context_node,
    stub_plan,
)
from app.agents.graph.schedule_finalize import schedule_finalize_node
from app.agents.graph.pipeline.usage_state import mark_noop
from app.agents.graph.reply_language import assistant_instructions_block, localize_reply, router_language_hint
from app.agents.graph.pipeline.thread_edits import (
    create_thread_planner,
    thread_apply_node,
)
from app.agents.graph.pipeline.thread_edits import thread_context as thread_context_fn
from app.agents.graph.routing import ASSIST_ROUTE, route_mapper_node
from app.agents.graph.intent_router import create_intent_router
from app.agents.graph.summaries import build_conversation_tail, build_posts_summary
from app.agents.shared.constants import (
    ARCHIVE_POSTS_INTENT, FORMAT_POST_INTENT, GENERATE_IMAGE_INTENT, PUBLISH_NOW_INTENT,
    REPLY_SEND_INTENT,
)
from app.agents.shared import turn_skills
from app.agents.shared.state_helpers import is_agent_source, is_assist_source
from app.agents.shared.turn_named import router_named_block
from app.agents.tools.handoff import HANDOFF_BRIEF_KEY
from app.services import turn_credits

logger = logging.getLogger(__name__)

POSTS_WORKFLOW_NAME = "posts_wf"


def _edit_photo_line(state: Any) -> str:
    """The router's fact that this turn's photo came from an image's Edit button."""
    from app.agents.graph.pipeline.image_offer_card import edit_photo

    entry = edit_photo(state)
    if entry is None:
        return ""
    return (f"PHOTO {entry.get('n')} OF THIS TURN came from an image's Edit button: the command is a change "
            "of that image (IMAGE) unless it asks only for words — the post's text, a caption, a question "
            "(then set text_only true).\n")


async def entry_shortcut(ctx: Context) -> Optional[Event]:
    """The turn's start that needs no model, shared by ``posts_entry`` and agent v2's
    ``agent_entry``: the board brought up to date, then a card button's or the dev stub's
    route (a structured plan, the click alone), else None.

    A saved card whose draft was deleted outside Studio leaves the board before any
    branch numbers it, as the session's GET already hides it (sessions/board_view);
    one whose draft was edited outside it (the Calendar composer) takes that edit
    first, so no branch edits the stale text and writes it back (draft_pull).
    Each saved draft's edit version as read here guards the turn's write onto it: a save
    made elsewhere while the turn runs is kept (``edit_drafts.TURN_DRAFT_VERSIONS_KEY``).
    """
    from app.agents.graph.pipeline.edit_drafts import TURN_DRAFT_VERSIONS_KEY
    from app.services.sessions.board_view import drop_board_posts, turn_board
    from app.services.sessions.draft_pull import apply_pull

    state = ctx.state
    snapshot = state.to_dict() if hasattr(state, "to_dict") else dict(state)  # ADK State, or a dict
    board = await asyncio.to_thread(turn_board, snapshot)
    drop_board_posts(state, board["gone"])
    apply_pull(state, board["drafts"])
    waits = board.get("shadow_delays") or {}
    if waits:
        state["posts"] = [{**p, "part_delays": waits[str(p.get("id"))]}
                          if p.get("part_delays") is None and str(p.get("id")) in waits else p
                          for p in state.get("posts") or []]
    state[TURN_DRAFT_VERSIONS_KEY] = dict(board.get("versions") or {})
    if button_intent(state) == GENERATE_IMAGE_INTENT:
        state["_turn_intent"] = "IMAGE"
        # The skills sent with the press are the image's (no router: no auto ones), logged
        # as the image model gets them (``image_run.draw``).
        # A card's Generate: the image is the whole turn, no model reads it.
        return Event(route=IMAGE_RUN_ROUTE)
    if button_intent(state) == FORMAT_POST_INTENT:
        # A card's Format: the fast formatter on the one post, no other model.
        state["_turn_intent"] = "EDIT"
        return Event(route=FORMAT_ROUTE)
    start_source_request(ctx)
    if button_intent(state) == ARCHIVE_POSTS_INTENT:
        # The archive offer's button: the click is the whole request, no model reads it.
        state["_turn_intent"] = "SCHEDULE"
        return Event(route="ARCHIVE_POSTS")
    if button_intent(state) == PUBLISH_NOW_INTENT:
        # A publish confirmation's Publish now: the click alone publishes.
        state["_turn_intent"] = "SCHEDULE"
        return Event(route="PUBLISH_CONFIRMED")
    if button_intent(state) == REPLY_SEND_INTENT:
        # A reply card's Send: the click alone sends, re-checked.
        state["_turn_intent"] = "CONSULT"
        return Event(route=REPLY_SEND_ROUTE)
    if button_intent_of(state) is not None or stub_plan(state) is not None:
        # The post card's placing button (a plan built in code), or the dev stub
        # (settings.studio_stub_turn, services/sessions/stub_turn.py): a structured
        # plan skips the router as it skips the planner — no model call.
        state["_turn_intent"] = "SCHEDULE"
        return Event(route="SCHEDULE")
    return None


def stub_branch(state: Any) -> Optional[Event]:
    """The dev stub's create or edit (stub_turn.py): its branch runs with the stub's
    plan (no router, no planner) and writer output. An edit's plan goes straight
    to its dispatch; a create's through link_context, which hands it on."""
    from app.services.sessions.stub_turn import stub_edit_plan, stub_of

    if stub_of(state, "CREATE") is not None:
        state["_turn_intent"] = "CREATE"
        return Event(route="CREATE")
    edit_plan = stub_edit_plan(state)
    if edit_plan is not None:
        state["_turn_intent"] = "EDIT"
        return Event(route="EDIT", output=edit_plan)
    return None


async def posts_entry_node(ctx: Context, node_input: Any):
    """Build the intent_router payload from the stashed turn message/tail.

    structure_only posts + a short tail: the router classifies the *current command*
    and reads the tail only to resolve what it refers to (a follow-up, an accepted
    offer, an answer to the last reply's question, "it" after an image).

    Async generator: yields the ``intent_router`` progress chip ("Analyzing
    request...") up-front — before the classifier LLM round-trip — so the user
    sees activity immediately instead of waiting on the model. The intent_router
    agent re-emits the same chip when it runs; the FE collapses the consecutive
    duplicate.
    """
    state = ctx.state
    session = ctx.session
    shortcut = await entry_shortcut(ctx)
    if shortcut is not None:
        yield shortcut
        return
    stub = stub_branch(state)
    if stub is not None:
        yield stub
        return
    yield progress_event("intent_router")
    # The selected account's posting language, when missing or stale, is read beside
    # the router's call; a create turn's dispatch picks it up.
    start_account_language(ctx)
    # So is the current message's link, which a create turn's link node adopts.
    start_link_prefetch(ctx)
    # The user's "Fix & Format" skill chosen: one fast call formats their text or a board post,
    # else the router takes the turn with the skill as guidance (skill_format).
    fast: dict = {}
    async for event in skill_format.run(ctx, fast):
        yield event
    if fast.get("handled"):
        cancel_link_prefetch(ctx, "the skill's fast path took the turn")
        return
    if refused := await turn_credits.floor_refusal(state):  # let in for a format it turned out not to be
        cancel_link_prefetch(ctx, "the turn is refused for credits")
        mark_noop(state)
        yield Event(message=await localize_reply(state, refused))
        return
    message = state.get("_turn_message", "")
    # Give the classifier the PRIOR exchange — excluding THIS turn (the runner
    # already appended the current user message and we just yielded a progress
    # chip). Without it a bare follow-up like "now check for android" right after
    # a how-to answer reads as a fresh topic and misroutes to CREATE; the
    # conversational-follow-up rule needs to SEE that the last turn was a CONSULT.
    router_tail = build_conversation_tail(
        session, max_turns=4, exclude_invocation_id=getattr(ctx, "invocation_id", None), settings_asks=True,
    )
    # A question can be the user's draft in an idea project or a request for
    # advice in the Post assistant. Give the classifier the selected surface;
    # it still decides the intent and the other routing fields. A Studio
    # input chat ("agent") picked no surface: it assumes neither.
    if is_agent_source(state):
        mode_line = "MODE: AGENT\n"
    elif is_assist_source(state):
        mode_line = "MODE: ASSIST\n"
    elif state.get("studio_source") == "idea":
        mode_line = "MODE: IDEA\n"
    elif state.get("studio_source") == "link":
        mode_line = "MODE: LINK\n"
    else:
        mode_line = ""
    # On the uk UI the router gets the UI's language to break a uk/ru tie.
    language_line = router_language_hint(state)
    # A structured fact the router cannot see in a 4-turn tail of prose: the previous
    # reply was the archived-posts listing, so "…" points into it.
    archive_line = (
        "THE PREVIOUS REPLY LISTED THE ARCHIVED POSTS — a delete by number or ordinal "
        "points into that list: MANAGE, unless it names a thread part.\n"
        if follows_archive_reply(state) else ""
    )
    # The photos this turn sent, as a fact only (no reading here): a turn of
    # photos alone has no words for the router to classify.
    # And one line per photo of the chat as read so far, so a "look again at photo 2"
    # can name it (RouteDecision.photo_reread).
    photos_line = this_turn_photos_line(state, message) + _edit_photo_line(state) + photos_router_lines(state)
    payload = (
        f"{mode_line}{language_line}{assistant_instructions_block(state)}{archive_line}{photos_line}{router_named_block(state)}"
        "=== CURRENT COMMAND TO CLASSIFY (this is the decisive text; base intent on it, not history or post bodies):\n"
        f"{message}\n===\n\n"
        "=== SESSION STRUCTURE (counts + selection only; no content for substance detection):\n"
        f"{build_posts_summary(state, structure_only=True)}\n\n"
        f"{batch_block(state)}\n"
        "=== RECENT CONVERSATION (prior turns: use it to resolve follow-ups, offers, answers and 'it' after an image):\n"
        f"{router_tail}\n"
        f"\n{source_request_block(state)}"
    )
    # The user's auto-apply skills, last: per user and turn, after everything else.
    skills = turn_skills.catalog_block(state)
    logger.info("[ROUTER] payload chars=%d skill catalog chars=%d", len(payload) + len(skills), len(skills))
    yield Event(route="CLASSIFY", output=payload + skills)


def handoff_map_node(ctx: Context, node_input: Any):
    """After the consultant's reply: into the writer if it left a brief, else done.

    ``_handoff_brief`` is written by the ``hand_off_to_writer`` tool during the
    consultant's run and reset per turn by domain_entry_node. The brief stays in
    state for link_context/planner.
    """
    if ctx.state.get(HANDOFF_BRIEF_KEY):
        logger.info("[GRAPH] handoff_map: consultant handed off -> WRITE")
        return Event(route="WRITE")
    cancel_link_prefetch(ctx, "the Post assistant did not hand off")
    return Event(route="DONE")


def assist_done_node(ctx: Context, node_input: Any) -> None:
    """Silent terminal for a consultant turn without hand-off (returning None emits no
    event; routing to no edge would log an ADK warning every conversational turn), and
    for an edit turn that hands on to no save or schedule (``edit_first``)."""
    return None


def build_posts_workflow(model_slug: Optional[str] = None, model_picked: bool = True) -> Workflow:
    """Posts domain sub-workflow: classify -> create/edit/thread/manage/consult/assist.

    ``model_slug`` is the user's selected model; only the consultant (Post assistant)
    runs on it, everything else stays on the fast model. ``model_picked``: whether
    the user chose it in the picker.
    """
    posts_entry = FunctionNode(func=posts_entry_node, name="posts_entry")
    intent_router = create_intent_router()
    route_map = FunctionNode(func=route_mapper_node, name="route_mapper")
    # The chat's photos read once (new ones, and those the router names to look at
    # again), between the router and its branches: every branch reads their notes.
    chat_photos = FunctionNode(func=chat_photos_node, name="chat_photos")

    studio_reply = create_studio_reply_agent()
    # Before a question, an edit or a thread edit: an old chat's source is read
    # again by the current reader. One instance per arm: each has one edge.
    consult_source = FunctionNode(func=chat_source_node, name="consult_source")
    # The Post assistant's: the message's link read first, else as above.
    assist_source = FunctionNode(func=assist_source_node, name="assist_source")
    edit_source = FunctionNode(func=chat_source_node, name="edit_source")
    thread_source = FunctionNode(func=chat_source_node, name="thread_source")
    consultant = create_consultant_agent(model_slug, model_picked)
    handoff_map = FunctionNode(func=handoff_map_node, name="handoff_map")
    assist_done = FunctionNode(func=assist_done_node, name="assist_done")
    # Deterministic answer for "check this account" — links to the real tools
    # instead of writing posts about the handle.
    account_check = FunctionNode(func=account_check_node, name=ACCOUNT_CHECK_NODE)

    # Manage pipeline (deterministic plan -> apply, like edit/thread)
    manage_context = FunctionNode(func=manage_context_fn, name="manage_context")
    manage_planner = create_manage_planner()
    manage_apply = FunctionNode(func=manage_apply_node, name="manage_apply")
    manage_finalize = FunctionNode(func=manage_finalize_node, name="manage_finalize")
    # The archive offer's click (pipeline/archive_offer.py): the reply is SCHEDULE's, from its results.
    archive_posts = FunctionNode(func=archive_confirmed_node, name="archive_posts")

    # Schedule pipeline: calendar actions, planned by a model, run in code
    schedule_context = FunctionNode(func=schedule_context_node, name="schedule_context")
    schedule_planner = create_schedule_planner()
    # rerun_on_resume: "fix them" shortens a text through the edit chain's writer, a child node.
    schedule_apply = FunctionNode(func=schedule_apply_node, name="schedule_apply", rerun_on_resume=True)
    # rerun_on_resume: a copy's network version is written here (copy_versions, a writer child node).
    schedule_finalize = FunctionNode(func=schedule_finalize_node, name="schedule_finalize", rerun_on_resume=True)
    publish_confirmed = FunctionNode(func=publish_confirmed_node, name="publish_confirmed")
    # A reply card's Send (pipeline/reply_send.py): terminal, its own reply and card.
    reply_send = FunctionNode(func=reply_send_node, name="reply_send")
    # The composer's Generate image (image_run.py): terminal, its own reply and card.
    image_run = FunctionNode(func=image_run_node, name="image_run")
    # A card's Format (format_post.py): terminal, its own fixed reply.
    format_post = FunctionNode(func=format_post_node, name="format_post")
    # An image asked for in words (image_planner.py): planned, then drawn in the turn (image_draw.py).
    image_context = FunctionNode(func=image_context_node, name="image_context")
    image_planner = create_image_planner()
    image_offers = FunctionNode(func=image_offers_node, name="image_offers")
    image_done = FunctionNode(func=image_done_node, name="image_done")

    # Creation pipeline
    link_context = FunctionNode(func=link_context_node, name="link_context")
    post_planner = create_post_planner()
    # rerun_on_resume: required for nodes that dynamically schedule children
    # via ctx.run_node (the parent re-runs to collect child results on resume).
    create_dispatch = FunctionNode(
        func=create_dispatch_node, name="create_dispatch", rerun_on_resume=True
    )
    # The new posts' placement (a calendar chat's default or the plan's) and image offer.
    create_place = FunctionNode(func=create_place_node, name="create_place")
    # The image the create asked for ("a post with an image"), drawn once the posts are written.
    create_draw = FunctionNode(func=draw_node, name="create_draw")
    create_finalize = FunctionNode(func=create_finalize_node, name="create_finalize")

    # Edit pipeline
    edit_context = FunctionNode(func=edit_context_node, name="edit_context")
    edit_planner = create_edit_planner()
    edit_dispatch = FunctionNode(
        func=edit_dispatch_node, name="edit_dispatch", rerun_on_resume=True
    )
    # The image an edit asked for, drawn after its text ops.
    edit_draw = FunctionNode(func=draw_node, name="edit_draw")
    edit_finalize = FunctionNode(func=edit_finalize_node, name="edit_finalize")
    edit_done = FunctionNode(func=assist_done_node, name="edit_done")

    # Thread-edit pipeline (one planner retry before deterministic apply)
    thread_context = FunctionNode(func=thread_context_fn, name="thread_context")
    thread_planner = create_thread_planner()
    thread_apply = FunctionNode(
        func=thread_apply_node, name="thread_apply", rerun_on_resume=True
    )
    thread_finalize = FunctionNode(func=edit_finalize_node, name="thread_finalize")

    return Workflow(
        name=POSTS_WORKFLOW_NAME,
        edges=[
            ("START", posts_entry),
            (posts_entry, {
                "CLASSIFY": intent_router,
                "ARCHIVE_POSTS": archive_posts,
                "PUBLISH_CONFIRMED": publish_confirmed,
                REPLY_SEND_ROUTE: reply_send,
                "SCHEDULE": schedule_context,
                "CREATE": link_context,
                "EDIT": edit_dispatch,  # a dev-stub plan
                IMAGE_RUN_ROUTE: image_run,
                FORMAT_ROUTE: format_post,
            }),
            (publish_confirmed, schedule_finalize),
            (archive_posts, schedule_finalize),
            (intent_router, chat_photos),
            (chat_photos, route_map),
            (route_map, {
                "CONSULT": consult_source,
                ASSIST_ROUTE: assist_source,
                "CREATE": link_context,
                "EDIT": edit_source,
                "THREAD_EDIT": thread_source,
                "MANAGE": manage_context,
                "SCHEDULE": schedule_context,
                "ACCOUNT_CHECK": account_check,
                "IMAGE": image_context,
            }),
            # Post assistant: the chat's source first (the consultant answers from it),
            # then after its reply into the writer if it handed off.
            # Same link_context instance as the CREATE arm (Graph dedupes by id).
            (assist_source, consultant),
            (consultant, handoff_map),
            (handoff_map, {
                "WRITE": link_context,
                "DONE": assist_done,
            }),
            # Creation pipeline: link/context -> plan -> fan-out -> place -> finalize.
            # link_context FAILs straight to finalize (relay extraction errors).
            (link_context, {
                "PLAN": post_planner,
                "APPLY": create_dispatch,  # a dev-stub plan
                "FAIL": create_finalize,
            }),
            (post_planner, create_dispatch),
            (create_dispatch, create_place),
            (create_place, create_draw),
            (create_draw, create_finalize),
            (consult_source, studio_reply),
            # Edit pipeline
            (edit_source, edit_context),
            (edit_context, edit_planner),
            (edit_planner, edit_dispatch),
            (edit_dispatch, edit_draw),
            (edit_draw, edit_finalize),
            # An edit asked with a save, a schedule or a new post (pipeline/edit_first.py) hands the turn on.
            (edit_finalize, {"MANAGE": manage_context, "SCHEDULE": schedule_context, "CREATE": link_context,
                             DEFAULT_ROUTE: edit_done}),
            # Thread-edit pipeline
            (thread_source, thread_context),
            (thread_context, thread_planner),
            (thread_planner, thread_apply),
            (thread_apply, thread_finalize),
            (thread_finalize, {"MANAGE": manage_context, "SCHEDULE": schedule_context, "CREATE": link_context,
                               DEFAULT_ROUTE: edit_done}),
            # Manage pipeline
            (manage_context, manage_planner),
            (manage_planner, manage_apply),
            # Posts named by content that are not on the board: SCHEDULE finds them.
            (manage_apply, {"SCHEDULE": schedule_context, DEFAULT_ROUTE: manage_finalize}),
            # Images in words: context -> plan -> drawn, then done; or, asked with a save or a
            # schedule (pipeline/image_first.py), on to that branch with the image on the post.
            (image_context, image_planner),
            (image_planner, image_offers),
            (image_offers, {
                IMAGE_DONE_ROUTE: image_done,
                "MANAGE": manage_context,
                "SCHEDULE": schedule_context,
            }),
            # Schedule pipeline (a dev-stub plan goes straight to apply)
            (schedule_context, {
                "PLAN": schedule_planner,
                "APPLY": schedule_apply,
            }),
            (schedule_planner, schedule_apply),
            # A post found by a search (schedule.run_search): the planner runs once more on the longer list.
            (schedule_apply, {"FIND": schedule_context, DEFAULT_ROUTE: schedule_finalize}),
            # "Edit my Friday post": the open op put it on the board, the edit runs next (edit_first).
            (schedule_finalize, {"EDIT": edit_source, DEFAULT_ROUTE: edit_done}),
        ],
    )
