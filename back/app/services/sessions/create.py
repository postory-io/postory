"""Creating a chat session: its initial ``state`` and the source-post preload.

Moved out of ``create_session_route`` in ``app/api/routes/sessions.py``. The route
keeps the per-account cap (``count_user_sessions`` is patched on the route module
by ``tests/test_sessions_creation_limits.py``) and the rate limit; everything after
the cap is :func:`create_chat_session`. A refused mode raises
:class:`~app.services.sessions.errors.ModeNotAllowed` before anything is written.

"""

from datetime import datetime, timezone
from uuid import uuid4

from app.agents.shared.browser_capture import capture_state
from app.agents.shared.constants import UNSENT_MESSAGE_KEY
from app.models.user import User
from app.schemas.session import CreateSessionRequest
from app.services import model_choice, plan_limits
from app.services.calendar_timezone import saved_tz
from app.services.adk_session import (
    create_session,
    update_session_state,
)
from app.services.loop_safe_locks import run_off_loop
from app.services.post_formats import format_option
from app.services.posts import apply_thread_parts, strings_to_parts
from app.services.session_connection_state import build_social_connection_state
from app.services.sessions.accounts import accounts_state, primary_fields, require_accounts_open, resolve_accounts
from app.services.sessions.modes import _resolve_model_state, _resolve_surface_and_mode
from app.services.sessions.naming import session_title
from app.services.sessions.turn_skills import create_skills_state, cut_skill_slugs
from app.services.skills import resolve_skills

def require_active_accounts(db, data: CreateSessionRequest, current_user: User) -> None:
    """Refuse a new chat for an account the plan suspended: the coded
    ``connection_suspended`` 429 the queue and publish raise, before anything is
    written. ``POST /api/sessions`` (Studio's New chat) calls it; not
    ``create_chat_session`` itself, since a feed's start reads any ``LimitExceeded`` as "out of credits" and would pause every feed."""
    wanted = data.social_connection_ids or ([data.social_connection_id] if data.social_connection_id else [])
    # Paused ones too: dropped here, the chat would start without the account picked and say nothing.
    connections = resolve_accounts(db, current_user, wanted, include_paused=True)
    # A network the user may not use is the truer refusal: no slot bought opens it.
    require_accounts_open(current_user, connections)
    for connection in connections:
        plan_limits.require_connection_active(db, current_user, connection.id)


def build_initial_state(
    db, data: CreateSessionRequest, current_user: User, session_id: str, *, elements: bool = True,
) -> dict:
    """The state a new session is created with. Raises ``ModeNotAllowed``, and 403
    ``network_not_available`` for an account on a network the user may not use. ``elements``:
    the first message's ``@slug`` elements are the user's own (off for a feed item's
    text); what its turn would refuse (``element_message_too_long``) is refused here."""
    from app.services.element_text import Expanded, expand_message
    from app.services.chat_attachments import element_photos
    from app.services.chat_attachments.registry import BY_MESSAGE

    found = expand_message(db, current_user.id, data.message) if elements else Expanded(
        text=data.message, title=data.message,
    )
    # Store full objects {slug, name} in state
    # Initialize all template variables with defaults for ADK template injection
    state: dict = {
        "_session_id": session_id,
        "_user_id": str(current_user.id),
        "mode": None,
        "post_type": None,
        "models": None,
        "char_limit": None,
        "language": None,
        "selected_post_id": None,
        "archived_posts": [],
        # The request's zone, else the one saved on the profile (an API or MCP chat sends none).
        "_timezone": data.timezone or saved_tz(current_user),
        "studio_source": data.studio_source,
        "surface": "posts",
    }
    state["surface"], state["mode"] = _resolve_surface_and_mode(db, data, current_user)
    # Its card by slug: a sent name or description is never kept, a removed format is none.
    state["post_type"] = format_option(data.post_type)
    if data.model:
        state["models"] = _resolve_model_state(db, data.model)
    else:
        # The model the user chose as theirs (``services/model_choice``); none, the app's default writes.
        state["models"] = model_choice.text_option(db, current_user.agent_preferences)
    if data.char_limit is not None:
        state["char_limit"] = data.char_limit
    if data.languages:
        state["language"] = [{"slug": l.slug, "name": l.name} for l in data.languages]

    # The chat's accounts, the main one first (social_connection_ids wins over the
    # single id): stored for voice filtering, display and per-network versions.
    wanted = data.social_connection_ids or ([data.social_connection_id] if data.social_connection_id else [])
    connections = resolve_accounts(db, current_user, wanted)
    # Before anything is written: a network in preview the user may not use.
    require_accounts_open(current_user, connections)
    if connections:
        state.update(primary_fields(connections[0]))
        # Resolved per-account settings the agents read out of session state.
        # Shared with send_message so the two can't drift (they did: enriched_bio
        # was read by the agents and written by neither).
        state["_social_connection_data"] = build_social_connection_state(
            db, connections[0], current_user
        )
        state.update(accounts_state(db, current_user, connections))

    # The skills chosen for the chat's first message: that turn's alone
    # (sessions/turn_skills.py keeps them for it, then every turn sends its own);
    # past the cap, refused (422 skill_limit_reached).
    state.update(create_skills_state(db, current_user, data, element_ids=found.skill_ids))

    # The connectors its first message names by ``@slug``, loaded for its turns.
    from app.services.sessions.turn_connectors import create_state as connectors_state

    state.update(connectors_state(db, current_user, data, typed=elements))

    # More images than its first message takes is that turn's refusal (``element_too_many_photos``).
    element_photos.plan(db, current_user.id, None, None, element_photos.once(element_photos.named_in(found.items, BY_MESSAGE)))

    # Set session_name (the first message, cut at a word boundary) and
    # last_activity at creation
    # (its typed `/slug`s out: the title is the words, ``turn_skills.cut_skill_slugs``)
    slugs = [s.slug for s in resolve_skills(db, current_user.id, data.skill_ids)] if data.skill_ids else []
    msg_text = cut_skill_slugs(found.title, slugs).strip()
    if msg_text:
        state["session_name"] = session_title(msg_text)
        state["last_message"] = msg_text[:160]
        # The text as typed, whole and with its `/slug`s: a first turn that never goes puts it
        # back in the composer with its chips; the first dispatched turn clears it.
        state[UNSENT_MESSAGE_KEY] = data.message
    state["last_activity"] = datetime.now().timestamp()
    # A "Customize with AI" project (source_post_id) is a draft repurpose — pure
    # generation. Default it when the client sent no source (an explicit source wins),
    # before the session is written, so the graph never sees it as an untagged
    # (legacy → consultant) chat.
    if data.source_post_id and not state.get("studio_source"):
        state["studio_source"] = "draft"
    return state


def _copy_source_post(db, user_id, source_post_id) -> dict | None:
    """Copy the source post into a session shadow and return its board post; None when
    the user has no such post. All the preload's database and storage work, in one call."""
    from app.models.post import Post
    from app.services.media import copy_post_media
    from app.services.sessions.post_updates import thread_parts
    from app.services.studio_post_ops import board_accounts

    source_post = db.query(Post).filter(
        Post.id == source_post_id,
        Post.user_id == user_id,
    ).first()
    if not source_post:
        return None
    is_thread = source_post.is_thread
    parts = (
        thread_parts([source_post.content, *[s.content for s in sorted(source_post.segments, key=lambda s: s.position)]])
        if is_thread
        else None
    )

    delays = [None, *[s.delay_seconds for s in sorted(source_post.segments, key=lambda s: s.position)]]

    # Shadow DB post: the editing/scheduling/publishing home for the
    # pre-loaded post (and where uploaded media lives).
    shadow_post = Post(
        id=uuid4(),
        user_id=user_id,
        content=source_post.content,
        status="session_shadow",
        model=source_post.model,
        social_connection_id=source_post.social_connection_id,
        topic_tag=source_post.topic_tag,
        community_id=source_post.community_id,
        share_with_followers=source_post.share_with_followers,
        is_ghost=source_post.is_ghost,
        per_connection_settings=dict(source_post.per_connection_settings or {}),
        created_via="session",
    )
    db.add(shadow_post)
    db.commit()

    # For threads, recreate the segments on the shadow so each part's
    # media maps onto the right part (mirror create_post_from_session).
    segment_id_map: dict = {}
    if is_thread:
        apply_thread_parts(
            db, shadow_post, strings_to_parts(parts, source_post.content, delays), user_id
        )
        db.commit()
        db.refresh(shadow_post)
        src_segs = sorted(source_post.segments, key=lambda s: s.position)
        dst_segs = sorted(shadow_post.segments, key=lambda s: s.position)
        for src, dst in zip(src_segs, dst_segs):
            segment_id_map[src.id] = dst.id

    copy_post_media(db, source_post.id, shadow_post.id, user_id, segment_id_map)

    # Create a session post entry with the shadow post reference
    now = datetime.now(timezone.utc)
    return {
        "id": str(uuid4()),
        "post": source_post.content,
        "parts": parts,
        "part_delays": delays,
        "is_thread": is_thread,
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
        "model": source_post.model,
        "topic_tag": source_post.topic_tag,
        "community_id": source_post.community_id,
        "share_with_followers": source_post.share_with_followers,
        "is_ghost": source_post.is_ghost,
        # The draft's accounts, own versions and settings, as the ``open`` op's board post has them: a
        # three-account draft opened with only its main account.
        **board_accounts(source_post),
        "db_post_id": str(shadow_post.id),
    }


async def preload_source_post(db, current_user: User, session_id: str, source_post_id) -> None:
    """Pre-load the source post (e.g. "Customize with AI" flow).

    Carries the full thread (all parts + per-part media), not just part 1. The copy runs
    off the event loop: its media would hold up every other request of the process.
    """
    user_id = current_user.id
    board_post = await run_off_loop(_copy_source_post, db, user_id, source_post_id)
    if board_post is None:
        return
    await update_session_state(
        user_id=user_id,
        session_id=session_id,
        with_events=False,
        state_delta={"posts": [board_post], "selected_post_id": board_post["id"]},
    )


async def create_chat_session(
    db, current_user: User, data: CreateSessionRequest, session_id: str | None = None,
    extra_state: dict | None = None, *, elements: bool = True,
) -> str:
    """Write a new session (after the route's cap check) and return its id.

    ``session_id`` is given only by a caller that claimed the id first (MCP
    ``generate_post``: the generation's own id).
    ``extra_state``: keys a caller's turn reads, written with the session (a feed
    item's own words, ``feeds/studio.py``). ``elements``: :func:`build_initial_state`."""
    session_id = session_id or str(uuid4())
    state = {**build_initial_state(db, data, current_user, session_id, elements=elements), **(extra_state or {})}
    if data.capture:
        # Shared from Chrome: the first turn reads its source from here, not from the message text.
        c = data.capture
        state.update(capture_state(c.kind, c.url, c.title, c.text, data.message))

    await create_session(current_user.id, state=state, session_id=session_id)

    # Increment onboarding sessions counter
    if not current_user.onboarding_completed_at:
        from app.services.onboarding import increment_sessions_created
        increment_sessions_created(db, current_user)

    if data.source_post_id:
        await preload_source_post(db, current_user, session_id, data.source_post_id)
    return session_id
