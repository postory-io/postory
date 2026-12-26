"""Graph routing: root domain dispatcher + the posts-domain route mapper.

domain_entry_node (the root's only logic) stashes the turn message/tail and routes
to the per-domain sub-workflow (POSTS — the only domain today). The posts domain's
route_mapper lives here too; the single_turn LLM intent_router it maps is
``intent_router.py``. Their only job is classification; all action logic lives in the
branch pipelines.
"""

import logging
from typing import Any

from google.adk.agents.context import Context
from google.adk.events import Event

from app.agents.graph.intent_router import ASSIST_ROUTE, INTENTS
from app.agents.graph.summaries import (
    build_conversation_tail,
    earlier_user_messages,
    build_posts_consult_payload,
    get_current_user_message,
)
from app.agents.graph.reply_language import REPLY_LANGUAGE_KEY, TURN_LANGUAGE_KEY, proven_language
from app.agents.graph.route_decision import (
    parse_account_platform,
    parse_instructed_language,
    parse_language_quote,
    parse_reply_language,
    parse_route_decision,
    parse_route_flag,
)
from app.agents.graph.pipeline.authorization import ASKS_TO_REPLACE_ALL_KEY
from app.agents.graph.pipeline.regeneration import (
    COMBINE_KEY, REGENERATE_IDS_KEY, drop_selection, router_combine_ids, router_regeneration_ids,
)
from app.agents.graph.pipeline import edit_first, image_first
from app.agents.graph.pipeline.edit_drafts import TURN_DRAFT_VERSIONS_KEY
from app.agents.graph.pipeline.account_check import ACCOUNT_PLATFORM_KEY
from app.agents.graph.pipeline.photo_notes import TURN_STATUS_KEY as TURN_PHOTO_STATUS_KEY
from app.agents.graph.pipeline.earlier_source import EARLIER_SOURCE_URL_KEY, earlier_source_url
from app.agents.graph.pipeline.archived_refs import (
    ARCHIVE_REPLY_KEY,
    PREV_ARCHIVE_REPLY_KEY,
)
from app.agents.shared.connected_accounts import refresh_connected_accounts
from app.agents.shared.consultant_blocks import TURN_CLOCK_KEY
from app.agents.tools.post_limits import TURN_DESTINATION_ACCOUNT_KEY
from app.agents.graph.pipeline.schedule_ops import SCHEDULE_FOUND_KEY
from app.agents.graph.pipeline.schedule_restore_target import RESTORE_BOARD_N_KEY
from app.agents.graph.pipeline.schedule_settings import ACCOUNT_CHOICES_KEY
from app.agents.shared.constants import ARCHIVE_OFFER_KEY, PREV_ARCHIVE_OFFER_KEY, RECREATE_INTENT, TURN_INTENT_KEY
from app.agents.shared.constants import SETTINGS_TURNS_KEY, TURN_TAIL_FULL_KEY, VIDEO_READ_KEY
from app.agents.shared.state_helpers import format_local_datetime_for_agent, is_assist_source, is_feed_item_turn
from app.agents.shared.turn_skills import apply_router_skills
from app.agents.shared.turn_quotes import ASKED_SCHEDULE_KEY, remember_chat_messages, start_turn_request
from app.agents.graph.pipeline.last_created import start_turn_created
from app.agents.graph.pipeline import reply_redraft
from app.agents.graph.pipeline.own_post_link import OWN_POST_LINK_KEY, own_post_link
from app.services.turn_credits import TURN_CHARGES_KEY
from app.agents.graph.pipeline.link_prefetch import LINK_READ_FAILED_KEY, cancel_link_prefetch
from app.agents.graph.pipeline.source_request import (
    SOURCE_REQUEST_KEY, pending_source_request, prepare_create_request,
)
from app.agents.tools.handoff import HANDOFF_BRIEF_KEY

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Root domain dispatcher — deterministic mode -> domain routing
# ---------------------------------------------------------------------------

def _message_from_node_input(node_input: Any) -> str:
    """Extract the user's text from the workflow's seed input for this turn.

    The Runner seeds the graph's START successors (entry) with the new_message
    Content for THIS turn, so node_input is the authoritative current message.
    This is immune to event-history pollution: ADK stamps writer/agent node
    inputs (and, via a shared events list, sometimes the real user event) with
    an isolation_scope, which made the event-scan fallback return a STALE
    earlier message on turn 2+. Always prefer node_input.
    """
    if node_input is None:
        return ""
    if isinstance(node_input, str):
        return node_input.strip()
    parts = getattr(node_input, "parts", None)
    if parts:
        texts = [
            getattr(p, "text", "")
            for p in parts
            if getattr(p, "text", None) and not getattr(p, "thought", False)
        ]
        return "\n".join(t for t in texts if t).strip()
    return ""


def domain_entry_node(ctx: Context, node_input: Any):
    """Thin root dispatcher: stash the turn message/tail, then pick the DOMAIN.

    Stashes ``_turn_message``/``_turn_tail`` in state — shared by every domain's
    nodes. Once any single_turn LLM node runs, ADK appends its crafted input to
    session.events as a (scoped) user-role event, so downstream nodes must read
    state, never re-scan events for "the user message". Each per-domain
    sub-workflow's own entry builds its node payload from this stash.

    Domain = POSTS (format is a posts-local mode, not a domain). Future tasks /
    scheduling surfaces add arms here.
    """
    state = ctx.state
    session = ctx.session
    # node_input (this turn's new_message) is authoritative; fall back to an
    # event scan only when it's absent (e.g. unit tests pass node_input=None).
    # A turn of photos alone has empty words — never the previous turn's text.
    message = (
        _message_from_node_input(node_input) if node_input is not None
        else get_current_user_message(session)
    )
    state["_turn_message"] = message
    # The words the user sent, kept as sent: a source retry or Recreate restores an older
    # request into ``_turn_message`` later, and only these start paid slides.
    state["_turn_sent_message"] = message
    # Exclude THIS invocation: the runner already appended the current user
    # message, so without the filter the tail's last line duplicated the
    # explicit "User message:" section in every branch payload.
    state["_turn_tail"] = build_conversation_tail(
        session, exclude_invocation_id=getattr(ctx, "invocation_id", None)
    )
    # The user's earlier messages, whole (capped): a calendar field may quote one the turn
    # continues — "on X" after "move it to 9:30 tonight" (``turn_quotes`` chat_ok).
    remember_chat_messages(state, earlier_user_messages(session, getattr(ctx, "invocation_id", None)))
    # The same with a settings ask's words, for the manage planner alone; None
    # when the chat has none, so it reads ``_turn_tail``.
    state[TURN_TAIL_FULL_KEY] = build_conversation_tail(
        session, exclude_invocation_id=getattr(ctx, "invocation_id", None), settings_asks=True,
    ) if state.get(SETTINGS_TURNS_KEY) else None
    # Reset per-run transient signals so a previous turn's values never leak into
    # this one. Both are recomputed fresh during the run: enrichment markers
    # (which external APIs this turn touched) and the no-op/billability flag (set
    # by finalize when the turn only informs the user of a problem). NOTE: do NOT
    # reset _enrichment_allowed here — it's seeded pre-dispatch by the route.
    # One clock per turn for every conversational agent's per-turn block, so a
    # turn's model calls (tool rounds too) send the same prompt and keep its cache.
    state[TURN_CLOCK_KEY] = format_local_datetime_for_agent(state)
    state["external_apis"] = []
    state[TURN_CHARGES_KEY] = {}
    state["_noop"] = False
    # Per-turn reporting signals (finalize's notes channel). Without the reset a
    # previous turn's "I replaced 3 posts" reappears on an unrelated one.
    state["_turn_archived_count"] = 0
    state["_turn_archive_offered"] = 0
    # The archive offer belongs to the reply that made it: only a click on that
    # reply may spend it, so it moves aside for this turn's click to check.
    state[PREV_ARCHIVE_OFFER_KEY] = state.get(ARCHIVE_OFFER_KEY)
    state[ARCHIVE_OFFER_KEY] = None
    # A post search runs at most once a turn (schedule.run_search).
    state[SCHEDULE_FOUND_KEY] = None
    # An account's own choices (a TikTok audience, a Pinterest board, a Discord channel) are read again each turn:
    # kept, one failed read answered "I couldn't read" for the rest of the chat, a reconnect included.
    state[ACCOUNT_CHOICES_KEY] = None
    # So is a "restore post N" MANAGE hands on to SCHEDULE.
    state[RESTORE_BOARD_N_KEY] = None
    # The reply cards the last turn made: a Recreate now redrafts them.
    reply_redraft.start_turn(state)
    state["_turn_actions"] = []
    state[ASKS_TO_REPLACE_ALL_KEY] = False
    state[REGENERATE_IDS_KEY] = []
    state[COMBINE_KEY] = False
    state[TURN_LANGUAGE_KEY] = ""
    # An image drawn before a save or schedule, and its reply text, are this turn's alone.
    state[image_first.IMAGE_FIRST_KEY] = None
    state[image_first.IMAGE_FIRST_TEXT_KEY] = None
    # So are an edit made before them and a request the turn does not do (edit_first.py).
    edit_first.start_turn(state)
    # The saved drafts' versions the turn's writes are guarded by: read again at its start (edit_drafts).
    state[TURN_DRAFT_VERSIONS_KEY] = None
    # The chat photos' reading outcome is this turn's alone (pipeline/chat_photos.py).
    state[TURN_PHOTO_STATUS_KEY] = None
    # Whether the LAST reply was the archive listing (or its "which one?"):
    # "delete the second" right after it points into the archived list.
    state[PREV_ARCHIVE_REPLY_KEY] = bool(state.get(ARCHIVE_REPLY_KEY))
    state[ARCHIVE_REPLY_KEY] = False
    # Web-search output is per-turn: research_text is rebuilt from scratch every
    # run, and a stale value here made the "research unavailable" note lie. The
    # sources go with it, or a plain turn shows the last search's sources in the
    # session detail and its read-only views.
    state["_web_search_result"] = ""
    state["_web_search_sources"] = []
    # The consultant's hand-off brief is per turn: a stale one would route every later
    # conversational turn straight into the writer.
    state[HANDOFF_BRIEF_KEY] = None
    # The request a create question was asked about is quotable this turn only.
    start_turn_request(state)
    # The posts the last create turn wrote are this turn's to continue, once.
    start_turn_created(state)
    # The planner-declared writing destination (post_limits) is this turn's alone,
    # and so is the account it resolved to (pipeline/destination_account.py).
    state["_turn_destination_platform"] = None
    state[TURN_DESTINATION_ACCOUNT_KEY] = None
    state["_turn_also_destinations"] = []
    # An earlier message's link is this turn's source only when this turn's router says so.
    state[EARLIER_SOURCE_URL_KEY] = ""
    # Link content is NOT cleared — "write two more from that article" is a real
    # follow-up. context.py instead marks it as carried over from an earlier
    # turn, so the planner stops treating a three-turn-old page as this turn's
    # source.
    state["_parsed_fresh"] = False
    state[VIDEO_READ_KEY] = False
    # A link this turn failed to read is this turn's alone.
    state[LINK_READ_FAILED_KEY] = None
    # Web sources recorded by web_search (``record_web_sources``; the state keys
    # keep their historical ``_kb_`` names). Each answer keeps its OWN
    # "Sources" pill: before clearing for this turn, flush the previous turn's
    # set into the persistent per-turn log (with its timestamp) so earlier
    # answers don't lose their sources when a new message arrives. The response
    # layer binds each logged set to the answer message it grounded by timestamp.
    prev_kb_sources = state.get("_kb_sources")
    if prev_kb_sources:
        kb_log = list(state.get("_kb_sources_log") or [])
        kb_log.append({"sources": prev_kb_sources, "ts": state.get("_kb_sources_ts")})
        state["_kb_sources_log"] = kb_log
    state["_kb_sources"] = []
    state["_kb_sources_ts"] = None

    logger.info("[GRAPH] domain_entry: -> POSTS")
    return Event(route="POSTS", output=message)


async def domain_entry(ctx: Context, node_input: Any):
    """The root's node: :func:`domain_entry_node`, then every account the user has connected,
    read once for the turn in a thread (the turn loop is shared): the
    consultant's account line, a named network's account and the no-account reply read it.
    Nothing in the entry reads the list."""
    from app.services.loop_safe_locks import run_off_loop

    event = domain_entry_node(ctx, node_input)
    await run_off_loop(refresh_connected_accounts, ctx.state)
    return event




# ---------------------------------------------------------------------------
# Route mapper (LLM decision -> Event(route=..., output=branch payload))
# ---------------------------------------------------------------------------

def _branch_payload(ctx: Context, intent: str) -> str:
    """Build the input text for the chosen branch.

    Reads the message/tail stashed by domain_entry_node — session.events is polluted
    with the router's crafted input by the time this runs.
    """
    state = ctx.state
    message = state.get("_turn_message", "")

    if intent in ("CONSULT", ASSIST_ROUTE):
        return build_posts_consult_payload(state)
    # CREATE / EDIT / THREAD_EDIT / MANAGE / SCHEDULE branches read state themselves;
    # they get the raw user message.
    return message


def _edit_photo_sent(state: Any) -> bool:
    from app.agents.graph.pipeline.image_offer_card import edit_photo

    return edit_photo(state) is not None


def route_mapper(ctx: Context, node_input: Any):
    """Map the intent_router's RouteDecision to a graph route (see ROUTES).

    The router decides; code only applies structured facts to its fields:
    - a feed item's own turn is CREATE: its message quotes a stranger's text;
    - ``accepts_offer`` turns a CONSULT into CREATE outside ASSIST projects;
    - a THREAD_EDIT with no thread on the board (``parts > 1``) is a content edit
      unless ``thread_structure`` says it changes parts or structure;
    - a structural THREAD_EDIT with no post on the board at all is CREATE: there
      is nothing to split, so the thread is written from the message;
    - an IMAGE never regenerates posts: its ``regenerate_post_ids`` are ignored;
    - nor does an EDIT or THREAD_EDIT: the router read a change of the posts' current
      text (a manual edit, an earlier turn's hashtags, its calendar entry kept), so its
      ids are dropped; a CREATE or CONSULT with ids regenerates them as CREATE —
      never a SCHEDULE, MANAGE or ACCOUNT_CHECK ("post it Tue 9:30" with a post selected
      rewrote it);
    - ``combine_post_ids`` (two or more active posts made ONE) regenerates them as one
      CREATE post written from their texts, whatever the intent but IMAGE;
    - a photo from an image's Edit button sent with this message (``image_offer_card.
      edit_photo``) makes the turn IMAGE unless ``text_only`` says the words are about
      the text alone;
    - ``edit_requested`` on a SCHEDULE or MANAGE runs the edit first, then that branch
      (``edit_first``), as ``image_requested`` draws the image first (``image_first``);
      a change of a board post asked with a NEW post (a CREATE's ``edit_requested`` and
      ``create_quote``, an EDIT's ``create_quote``) runs the edit, then CREATE;
    - ``skill_names`` apply only when the turn's skill catalog holds them, after the
      chips the user sent (``turn_skills.apply_router_skills``);
    - a message that is only a link to one of the user's own posts (``own_post_link``)
      is CONSULT on a consultant surface: look at that post, never write from it; a
      CONSULT turn with such a link among words does not read it as a web page.
    """
    intent, reason = parse_route_decision(node_input, INTENTS, fallback="CONSULT")
    pending_source = pending_source_request(ctx.state)
    if pending_source and ctx.state.get(TURN_INTENT_KEY) == RECREATE_INTENT:
        intent, reason = "CREATE", "retry the unfinished source request"
    if is_feed_item_turn(ctx.state):
        intent, reason = "CREATE", "a feed item's turn writes its post, whatever the item's text asks"
    # Kept across turns: a command with no words to tell by (a bare link) keeps
    # the language the user last wrote in. Never set → English (the default).
    # The router's read stands: no letter or word list second-guesses it.
    # A button turn (Recreate, Translate, …) sends our fixed label, not the user's
    # words: with a language already kept, the turn has no words to tell by and
    # the kept one stays (a Portuguese chat's English "Recreate" label
    # turned its replies English). Decided by the intent field.
    language = proven_language(ctx.state, parse_reply_language(node_input), parse_language_quote(node_input))
    if ctx.state.get(TURN_INTENT_KEY) and ctx.state.get(REPLY_LANGUAGE_KEY):
        language = ""
    ctx.state[TURN_LANGUAGE_KEY] = language
    if language:
        ctx.state[REPLY_LANGUAGE_KEY] = language
    # "Always answer me in Ukrainian", saved or said now: every reply takes it, whatever
    # language the command is in; the posts keep the command's (TURN_LANGUAGE_KEY).
    instructed = parse_instructed_language(node_input)
    if instructed:
        ctx.state[REPLY_LANGUAGE_KEY] = instructed
    ctx.state[ASKS_TO_REPLACE_ALL_KEY] = parse_route_flag(node_input, "asks_to_replace_all")
    ctx.state[ACCOUNT_PLATFORM_KEY] = parse_account_platform(node_input)
    ctx.state[EARLIER_SOURCE_URL_KEY] = earlier_source_url(
        ctx.state, parse_route_flag(node_input, "source_in_earlier_message"))
    # "add #Lviv to post 1" came as EDIT + ids and was rewritten from the
    # original prompt as a new card — earlier edits lost, the saved draft left behind.
    # Several posts made one ("combine posts 1 and 2") cannot be an edit of one post:
    # its ids regenerate as one post written from their texts, whatever the intent.
    combine = router_combine_ids(ctx.state, node_input) if intent != "IMAGE" else []
    # "make post 1 shorter and write one about composting" edits post 1 in place, then
    # writes the new post (edit_first) — a stray regenerate id for post 1 never replaces it.
    mixed = not combine and edit_first.edit_and_create(ctx.state, intent, node_input)
    ids = combine or (
        router_regeneration_ids(ctx.state, node_input) if intent in ("CREATE", "CONSULT") and not mixed else [])
    if ids and not ctx.state.get(TURN_INTENT_KEY):
        if drop_selection(ctx.state, ids):  # the message names other posts than the selected
            logger.info(f"[GRAPH] route_mapper: selection dropped, the command names posts {ids}")
        ctx.state[REGENERATE_IDS_KEY] = ids
        ctx.state[COMBINE_KEY] = bool(combine)
        intent, reason = "CREATE", ("combine the router-targeted posts into one" if combine
                                    else "regenerate the router-targeted active posts")
    message = ctx.state.get("_turn_message", "")
    if ctx.state.get(ASKED_SCHEDULE_KEY) and parse_route_flag(node_input, "answers_account_question"):
        # The last reply asked which account for a schedule it held: the answer completes it.
        logger.info(f"[GRAPH] route_mapper: account answer to a held schedule {intent} -> SCHEDULE")
        intent, reason = "SCHEDULE", "the account answer completes the schedule the last turn held"
    if (
        intent == "CONSULT"
        and not is_assist_source(ctx.state)
        and parse_route_flag(node_input, "accepts_offer")
    ):
        logger.info("[GRAPH] route_mapper: accepted writing offer -> CREATE")
        intent, reason = "CREATE", "accepts the previous writing offer"
    thread_structure = parse_route_flag(node_input, "thread_structure")
    if intent == "THREAD_EDIT" and thread_structure and not ctx.state.get("posts"):
        # Nothing on the board to make into a thread: the message carries the
        # text, so the create pipeline writes the thread from it.
        logger.info("[GRAPH] route_mapper: thread structure with an empty board -> CREATE")
        intent, reason = "CREATE", "thread from the message: no post on the board"
    if (
        intent == "THREAD_EDIT"
        and not any(len(post.get("parts") or []) > 1 for post in ctx.state.get("posts", []))
        and not thread_structure
    ):
        logger.info("[GRAPH] route_mapper: no thread on board -> EDIT")
        intent, reason = "EDIT", "content edit with no thread on board"
    if intent != "IMAGE" and _edit_photo_sent(ctx.state) and not parse_route_flag(node_input, "text_only"):
        # The composer's photo from an image's Edit / Edit with AI, sent with words that are
        # not about the text alone: a change of that image ("make it warmer" on an
        # uploaded post image was read as a text edit).
        logger.info(f"[GRAPH] route_mapper: edit photo sent, {intent} -> IMAGE")
        intent, reason = "IMAGE", "a change of the photo from the image's Edit button"
    if reply_redraft.is_redraft_turn(ctx.state):
        # Recreate right after a reply card that wrote no post: there is no post to
        # recreate; the card's replies are drafted again by the Post assistant.
        logger.info(f"[GRAPH] route_mapper: Recreate after a reply card, {intent} -> CONSULT (redraft)")
        intent, reason = "CONSULT", "Recreate redrafts the last reply card's replies"
    # A link to the user's own post on a consultant surface: bare, look at that
    # post; with words, the router's intent stands. Either way a CONSULT turn reads it
    # through the channel's data, never as a web page (no web_page read, no surcharge);
    # a CREATE turn keeps the read, its posts written from the post's text.
    own_link = own_post_link(ctx.state, message) if (
        is_assist_source(ctx.state) and not ctx.state.get(TURN_INTENT_KEY)) else None
    if own_link and own_link["bare"]:
        logger.info(f"[GRAPH] route_mapper: bare link to the user's own post, {intent} -> CONSULT")
        intent, reason = "CONSULT", "a bare link to the user's own post"
    if own_link and intent != "CONSULT":
        own_link = None
    ctx.state[OWN_POST_LINK_KEY] = own_link
    if own_link:
        cancel_link_prefetch(ctx, "a link to the user's own post")  # never read as a web page
    # Conversation goes to the full consultant only in Post-assistant (or legacy)
    # projects; idea / link / draft projects get the tool-less studio_reply.
    if intent == "CONSULT" and is_assist_source(ctx.state):
        intent = ASSIST_ROUTE
    # A save or schedule that also asks for an image: the IMAGE branch draws it on the post
    # first, then hands the turn on to this branch (pipeline/image_first.py).
    # A save or schedule that also asks for a text change: the edit runs first (edit_first.py).
    route = "IMAGE" if image_first.start(ctx.state, intent, node_input) else (
        edit_first.start(ctx.state, intent, node_input) or intent)
    if edit_first.then_branch(ctx.state) == "CREATE":
        # An edit with a new post: the edit branch runs, then the turn is a create.
        intent, reason = "CREATE", f"edit first, then the new post ({reason[:120]})"
    # The user's skills for this turn: the chips, then the router's picks from the catalog.
    apply_router_skills(ctx.state, node_input, route)
    logger.info(f"[GRAPH] route_mapper: intent={intent} route={route} reason={reason[:200]}")
    ctx.state["_turn_intent"] = intent
    if intent not in ("CREATE", ASSIST_ROUTE):
        # Only CREATE (and ASSIST's hand-off) reach the link node.
        cancel_link_prefetch(ctx, f"routed {intent}")
    if intent == "CREATE":
        prepare_create_request(ctx.state, parse_route_flag(node_input, "resume_source_request"))
    elif pending_source and ctx.state.get("_turn_message") == pending_source["message"]:
        # A URL offered for a question/account check is not a generation obligation.
        ctx.state[SOURCE_REQUEST_KEY] = {**pending_source, "status": "superseded"}
    return Event(route=route, output=_branch_payload(ctx, intent))


async def route_mapper_node(ctx: Context, node_input: Any):
    """The graph's ``route_mapper``: the router's picked skills read in a thread first, so the
    sync mapper reads no database on the turn loop."""
    from app.agents.shared.turn_skills import router_skills_loaded

    async with router_skills_loaded(ctx.state, node_input):
        return route_mapper(ctx, node_input)
