"""Source binding (the "Sources" pill) and the ``SessionDetailResponse`` every session route returns.

Moved out of ``app/api/routes/sessions.py``; that route re-exports every name.
Seven handlers built the same response field by field; they now share
:func:`build_session_detail`, which maps the same fields in the same way.
"""

from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID

from app.agents.shared.constants import ARCHIVE_OFFER_KEY
from app.schemas.session import (
    ArchiveOffer,
    ArchiveOfferPost,
    ChatMessage,
    ChatPhotoRef,
    KbSourceRef,
    MessageType,
    SessionDetailResponse,
)
from app.services.chat_attachments import registry as photo_registry
from app.services.sessions.accounts import chat_account_ids
from app.services.sessions.account_sources import attach_account_sources
from app.services.sessions.action_cards import attach_action_cards
from app.services.sessions.skills_used import attach_skills_used
from app.services.sessions.tool_sources import attach_connector_names
from app.services.sessions.board_view import apply_board, state_placements
from app.services.sessions.image_offers import apply_image_offers
from app.services.sessions.messages import events_to_messages
from app.services.studio_placement import origin_via
from app.services.sessions.state import (
    get_dropdown_from_state,
    get_dropdown_list_from_state,
    get_model_option_from_state,
    get_posts_from_state,
)


def attach_chat_photos(messages: list[ChatMessage], state) -> list[ChatMessage]:
    """Each user message's photos from the chat's registry, minus the deleted ones.

    Resolved per response (a delete or an expiry changes no event); a cached
    message is copied, never mutated. A message of photos alone, all deleted,
    leaves the chat.
    """
    from app.schemas.session import ChatDocumentRef
    from app.services.chat_attachments import doc_registry

    out: list[ChatMessage] = []
    for m in messages:
        ids, doc_ids = m._photo_ids, m._document_ids
        if m.type != MessageType.user or not (ids or doc_ids):
            out.append(m)
            continue
        refs = [ChatPhotoRef(**ref) for ref in photo_registry.resolve(state, ids)] if ids else []
        docs = [ChatDocumentRef(**ref) for ref in doc_registry.resolve(state, doc_ids)] if doc_ids else []
        if refs or docs or m.content.strip():
            update: dict = {}
            if ids:
                update["attachments"] = refs
            if doc_ids:
                update["documents"] = docs
            out.append(m.model_copy(update=update))
    return out


def attach_image_requests(messages: list[ChatMessage]) -> list[ChatMessage]:
    """Each image request's input photos, from its turn's ``image`` card (the same
    generation) once the card is on a reply; copies only."""
    references = {
        str(card.generation.id): card.references
        for m in messages if m.type == MessageType.agent
        for card in m.cards or [] if card.kind == "image" and card.generation is not None
    }
    out: list[ChatMessage] = []
    for m in messages:
        request = m.image_request
        if m.type == MessageType.user and request is not None and references.get(request.generation_id):
            request = request.model_copy(update={"references": references[request.generation_id]})
            m = m.model_copy(update={"image_request": request})
        out.append(m)
    return out


def _kb_sources_from_state(state) -> Optional[list]:
    """Sources for the latest turn (top-level, back-compat). Per-message
    ``kb_sources`` (attached via ``_attach_kb_sources``) is the source of truth
    the chat UI renders; this stays so older clients keep working."""
    return state.get("_kb_sources") or None


def _to_kb_refs(raw_sources) -> list[KbSourceRef]:
    """Coerce stored source dicts into KbSourceRef objects (skip malformed)."""
    refs: list[KbSourceRef] = []
    for s in raw_sources or []:
        if not isinstance(s, dict) or not s.get("source_id"):
            continue
        refs.append(KbSourceRef(
            source_id=str(s["source_id"]),
            title=s.get("title") or "",
            url=s.get("url"),
            tags=list(s.get("tags") or []),
        ))
    return refs


def _kb_source_sets(state) -> list[dict]:
    """Every per-turn source-set, oldest first: past turns flushed into
    ``_kb_sources_log`` plus the current (not-yet-flushed) turn in ``_kb_sources``.
    Each entry is ``{"sources": [...], "ts": <float|None>}``."""
    sets = list(state.get("_kb_sources_log") or [])
    current = state.get("_kb_sources")
    if current:
        sets = sets + [{"sources": current, "ts": state.get("_kb_sources_ts")}]
    return [s for s in sets if s.get("sources")]


def _reply(message: ChatMessage) -> bool:
    """An agent's reply (``id``: a message of no turn, e.g. an image drawn outside one)."""
    return message.type == MessageType.agent and message.id is None


def _attach_kb_sources(messages: list[ChatMessage], state) -> list[ChatMessage]:
    """Attach each turn's sources to the agent answer it grounded.

    A turn that searched the web records its source-set with the wall-clock time the tool ran
    (always BEFORE that turn's answer event). We bind each set, oldest first, to
    the earliest still-unbound agent message at/after that timestamp — i.e. that
    turn's answer — so every answer keeps its own "Sources" pill across later
    turns. Legacy sets without a timestamp fall back to the latest agent message.

    Returns a new list; cached ChatMessage objects are copied, never mutated.
    The account-data chip binds the same way, on the same two paths, and so do
    the Studio action cards (``action_cards.py``) and the applied skills
    (``skills_used.py``). A user message's photos are
    resolved here too, so every response that carries messages shows them.
    """
    # First: a turn's user message (which a deleted photo can take out of the chat
    # below) names the reply its skills bind to.
    messages = attach_skills_used(messages, state)
    messages = attach_chat_photos(messages, state)
    messages = attach_account_sources(messages, state)
    messages = attach_action_cards(messages, state)
    messages = attach_image_requests(messages)
    messages = attach_connector_names(messages, state)
    sets = _kb_source_sets(state)
    if not sets:
        return messages
    out = list(messages)
    used: set[int] = set()
    for s in sets:
        ts = s.get("ts")
        target: Optional[int] = None
        if ts is not None:
            for i, m in enumerate(out):
                if i in used or not _reply(m):
                    continue
                if m.timestamp.timestamp() >= ts:
                    target = i
                    break
        else:
            for i in range(len(out) - 1, -1, -1):
                if i in used or not _reply(out[i]):
                    continue
                target = i
                break
        if target is None:
            continue
        used.add(target)
        out[target] = out[target].model_copy(update={"kb_sources": _to_kb_refs(s["sources"])})
    return out


def _archive_offer(state: dict, posts) -> ArchiveOffer | None:
    """The latest reply's archive offer, its board posts narrowed to those still on
    the board; an offer with no post left is no offer.

    Written by the posts graph (``ARCHIVE_OFFER_KEY``, ``agents/graph/pipeline/archive_offer``)
    and reset every turn; its Cancel marks it ``dismissed`` (the card says so).
    """
    offer = state.get(ARCHIVE_OFFER_KEY)
    if not isinstance(offer, dict) or offer.get("kind") not in ("create", "manage") or not offer.get("offer_id"):
        return None
    active = {str(getattr(p, "id", "")) for p in posts or []}
    entries = [
        ArchiveOfferPost.model_validate(p) for p in offer.get("posts") or []
        if isinstance(p, dict) and (p.get("post_id") or p.get("session_post_id"))
        and (not p.get("session_post_id") or str(p["session_post_id"]) in active or offer.get("dismissed"))
    ]
    if not entries:
        return None
    return ArchiveOffer(offer_id=str(offer["offer_id"]), kind=offer["kind"], posts=entries,
                        dismissed=bool(offer.get("dismissed")))


def build_session_detail(
    detail_id: str,
    state: dict,
    messages: list[ChatMessage],
    latest_post,
    *,
    posts_session_id: str | None = None,
    board: dict | None = None,
    image_offers: dict | None = None,
    connector_approvals: dict | None = None,
    **extra: Any,
) -> SessionDetailResponse:
    """The response body, from messages that already carry their KB sources.

    ``posts_session_id`` is passed to ``get_posts_from_state`` (only GET does, so
    its mid-run overlays apply); ``board`` is the GET's read of the calendar
    (``board_view.read_board``): posts whose draft is gone leave, the rest and the
    receipts show where they stand now; ``image_offers`` the GET's read of what each
    image card's click made (``image_offers.read_image_offers``); ``extra`` carries
    the GET-only owner fields.
    """
    if board and board.get("drafts"):
        # A card whose draft was edited outside Studio shows the draft as it is now.
        from app.services.sessions.draft_pull import pull_drafts

        state = {**state, "posts": pull_drafts(state, board["drafts"])[0]}
    posts, archived_posts, selected_post_id = get_posts_from_state(state, session_id=posts_session_id)
    posts, archived_posts = state_placements(posts, state), state_placements(archived_posts, state)
    posts, messages = apply_board(posts, messages, board)
    # Each post's main account written out; every account the posts go to beside the default.
    from app.services.sessions.account_set import on_response, posts_account_ids

    posts = on_response(posts, state)
    messages = apply_image_offers(messages, image_offers)
    from app.services.sessions import turn_connectors

    # Each connector approval card as its call stands now.
    messages = turn_connectors.apply_approvals(messages, connector_approvals or {})
    from app.agents.shared.selection import stored_ids

    chosen = set(stored_ids(state))
    selected_post_ids = [p.id for p in posts if p.id in chosen]
    return SessionDetailResponse(
        id=UUID(detail_id),
        created_at=datetime.now(timezone.utc),
        title=state.get("session_name") or None,
        messages=messages,
        latest_post=latest_post,
        posts=posts,
        archived_posts=archived_posts,
        selected_post_id=selected_post_id,
        selected_post_ids=selected_post_ids,
        parsed_content=state.get("_parsed_content") or None,
        web_search_result=state.get("_web_search_result") or None,
        web_search_sources=state.get("_web_search_sources") or None,
        kb_sources=_kb_sources_from_state(state),
        archive_offer=_archive_offer(state, posts),
        mode=get_dropdown_from_state(state, "mode"),
        post_type=get_dropdown_from_state(state, "post_type"),
        model=get_model_option_from_state(state),
        char_limit=state.get("char_limit"),
        languages=get_dropdown_list_from_state(state, "language"),
        social_connection_id=state.get("social_connection_id"),
        social_connection_ids=chat_account_ids(state),
        posts_connection_ids=posts_account_ids(state),
        social_connection_platform=state.get("social_connection_platform"),
        social_connection_username=state.get("social_connection_username"),
        social_connection_avatar_url=state.get("social_connection_avatar_url"),
        studio_source=state.get("studio_source"),
        surface=state.get("surface") or "posts",
        created_via=origin_via(state),
        connectors_available=turn_connectors.connectors_available(state, messages),
        next_attachment_n=photo_registry.next_number(state),
        **extra,
    )


def _build_session_detail(session_id: str, session, messages, latest_post,
                          image_offers: dict | None = None) -> SessionDetailResponse:
    """Build a SessionDetailResponse from session data. Centralises field mapping. ``image_offers``: what each
    image and video card's click made (``image_offers.read_image_offers``), as the GET shows it."""
    messages = _attach_kb_sources(messages, session.state)
    return build_session_detail(session_id, session.state, messages, latest_post, image_offers=image_offers)


async def session_detail_for(session_id: str, session) -> SessionDetailResponse:
    """Parse ``session.events`` and build the detail every post route returns.

    With the GET's board read (``board_view.read_board``, off the loop): the card
    takes the posts of this response, so one without its placement lost its
    "Draft" / "Queued" / "Scheduled · time" line after any edit until a reload."""
    from app.services.images.chat_turn import shown
    from app.services.loop_safe_locks import run_off_loop
    from app.services.sessions.board_view import read_board
    from app.services.sessions.image_offers import read_image_offers

    messages, latest_post = events_to_messages(session.events, session_id=session_id)
    state = await run_off_loop(shown, session_id, session.state)
    messages = _attach_kb_sources(messages, state)
    board = await run_off_loop(read_board, state)
    offers = await run_off_loop(read_image_offers, state)
    from app.services.sessions.turn_connectors import read_approvals_now

    approvals = await run_off_loop(read_approvals_now, state.get("_user_id"), state)
    return build_session_detail(
        session_id, state, messages, latest_post, board=board, image_offers=offers, connector_approvals=approvals,
    )
