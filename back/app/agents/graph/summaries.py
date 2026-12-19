"""Compact, structured context builders for graph node inputs.

Unlike the classic engine's giant instruction displays, these produce the
minimum context each node needs: routers get truncated post summaries, edit
planners get full texts, conversational agents get a short history tail.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from app.agents.graph.progress import parse_progress_marker
from app.agents.shared.state_helpers import (
    get_config_list,
    get_post_type_display,
    selected_account_label,
)
from app.agents.slug_compat import normalize_model_slug
from app.agents.tools.post_limits import content_platform_for_turn, counting_platform
from app.services.chat_attachments import registry as photo_registry
from app.services.post_length import post_length

logger = logging.getLogger(__name__)

# Event authors whose text is part of the user-visible conversation.
# Internal node chatter (planners, writers, routers) is excluded.
# A Workflow authors its FunctionNode events with its OWN name, so finalize
# messages ("Created!"/"Updated!"/"Removed!"/format-reject) arrive under the
# sub-workflow name: "posts_wf" today ("assistant_wf"/"health_assistant" on legacy
# Account Assistant chats), "postory_root" for pre-split
# and direct-root events, "root_agent" for legacy classic-engine sessions.
# Agent v2 (graph/agent_v2): "chat_agent" writes the reply, "agent_wf" its FunctionNodes', and
# "agent_chat" is the one-node workflow around chat_agent.
CONVERSATION_AUTHORS = {
    "consultant",
    "chat_agent",
    "agent_wf",
    "agent_chat",
    "studio_reply",
    "health_assistant",
    "manager",
    "root_agent",
    "postory_root",
    "posts_wf",
    "assistant_wf",
}

MAX_TAIL_TURNS = 6
#: A tail turn's text, at most: enough to follow the conversation.
TAIL_TEXT_CHARS = 500
#: The create planner's bound on the newest long earlier user message, the link page's
#: own (``MAX_ARTICLE_LENGTH``): a paste it may be asked to keep word for word.
PLANNER_USER_TEXT_CHARS = 15_000
#: The tail of a session with no earlier turn: code's own value, read as that fact.
NO_PRIOR_CONVERSATION = "(no prior conversation)"
POSTS_CHECK_MAX_AGE = timedelta(hours=24)


def get_current_user_message(session: Any) -> str:
    """Text of the user message that started this invocation.

    The runner appends the new user message to the session (stamped with an
    invocation_id) before the workflow runs. Crafted single_turn node inputs
    are ALSO appended as user-role events, but bare: no invocation_id, and an
    isolation scope only when the node runs scoped. Both are skipped — only
    call this BEFORE any LLM node has run (domain_entry_node), or trust the
    invocation_id filter.
    """
    for event in reversed(session.events or []):
        if event.author != "user":
            continue
        if getattr(event, "isolation_scope", None):
            continue
        if not getattr(event, "invocation_id", None):
            continue
        text = _event_text(event)
        if text:
            return text
    return ""


def _event_text(event: Any) -> str:
    """Concatenated non-thought text parts of an event."""
    if not event.content or not event.content.parts:
        return ""
    texts = [
        part.text
        for part in event.content.parts
        if getattr(part, "text", None) and not getattr(part, "thought", False)
    ]
    return "\n".join(texts).strip()


def _photos_marker(session: Any, event: Any) -> str:
    """``[sent photos 3–4]`` for a user turn that sent photos, else ``""``."""
    delta = getattr(getattr(event, "actions", None), "state_delta", None)
    meta = photo_registry.turn_meta(delta)
    ids = photo_registry.meta_photo_ids(meta)
    marker = photo_registry.sent_photos_marker(getattr(session, "state", None), ids) if ids else ""
    # A turn's documents: "[sent document 2]", their own numbers.
    from app.services.chat_attachments import doc_registry

    docs = doc_registry.meta_ids(meta)
    numbers = [e["n"] for e in doc_registry.documents(getattr(session, "state", None)) if str(e["id"]) in set(docs)]
    if numbers:
        noun = "document" if len(numbers) == 1 else "documents"
        marker = " ".join(m for m in (marker, f"[sent {noun} {photo_registry.numbers_label(numbers)}]") if m)
    return marker


#: How the history shows a typed ask that changed a setting.
SETTINGS_ASK = "(changed a saved setting — the reply below says what was saved)"


def _conversation_turns(session: Any, exclude_invocation_id: str | None = None, *, photos: bool = False,
                        settings_asks: bool = False):
    """The user-visible turns of a session, NEWEST first, as ``(role, text)``.

    ``role`` is ``"User"`` or ``"Assistant"``. The one place the filtering lives,
    shared by every history builder: scoped events (per-writer crafted briefs),
    the excluded invocation, crafted single_turn inputs (user-authored, no
    invocation_id), progress-marker chips and authors outside
    ``CONVERSATION_AUTHORS`` are dropped. ``photos``: a user turn that sent photos
    leads with their marker (``[sent photos 3–4]``) and is kept with no words.
    """
    from app.agents.shared.constants import SETTINGS_TURNS_KEY

    # A typed ask that changed a setting reads as that, never its words: the
    # setting reaches each writer for the accounts it is for.
    # ``settings_asks``: their words kept, for a reader that writes no post (the router, the
    # manage planner: "forget that" names the rule just saved).
    settings_turns = set() if settings_asks else set(
        (getattr(session, "state", None) or {}).get(SETTINGS_TURNS_KEY) or [])
    for event in reversed(session.events or []):
        if getattr(event, "isolation_scope", None):
            continue
        if exclude_invocation_id and (
            getattr(event, "invocation_id", None) == exclude_invocation_id
        ):
            continue
        # Crafted node inputs are user-authored but carry no invocation_id.
        if event.author == "user" and not getattr(event, "invocation_id", None):
            continue
        text = _event_text(event)
        marker = _photos_marker(session, event) if photos and event.author == "user" else ""
        if marker:
            yield "User", f"{marker} {text}".strip()
            continue
        if not text or parse_progress_marker(text):
            continue
        if event.author == "user":
            yield "User", SETTINGS_ASK if getattr(event, "invocation_id", None) in settings_turns else text
        elif event.author in CONVERSATION_AUTHORS:
            yield "Assistant", text


def earlier_user_messages(session: Any, exclude_invocation_id: str | None = None) -> list[str]:
    """Every earlier message of the real user the session retains, whole, newest first.

    The same filtering as the tail (``_conversation_turns``), with no turn count and no
    clip: kept-words checks a planner's copy against each message on its own.
    """
    return [text for role, text in _conversation_turns(session, exclude_invocation_id) if role == "User"]


def build_conversation_tail(
    session: Any,
    max_turns: int = MAX_TAIL_TURNS,
    exclude_invocation_id: str | None = None,
    user_chars: int = TAIL_TEXT_CHARS,
    settings_asks: bool = False,
) -> str:
    """Last few user/assistant text turns, oldest first.

    Filters by author: the real user (non-scoped events only) and user-facing
    agents. Used to give single_turn nodes conversational awareness without
    chat mode.

    ``exclude_invocation_id``: drop every event from that invocation — pass the
    CURRENT turn's id so the tail shows only PRIOR turns. The runner has already
    appended this turn's user message (and a node may have emitted a progress
    chip) before this runs, so without it a small ``max_turns`` window captures
    THIS turn instead of the previous exchange — leaving e.g. the intent router
    blind to the fact that the last turn was a conversational answer.

    Progress-marker chips (``[progress:...]``) are always skipped: they are
    internal tool indicators, never part of the user-visible conversation.

    Each text is cut at ``TAIL_TEXT_CHARS``; the newest user message longer than that
    at ``user_chars``: the create planner passes ``PLANNER_USER_TEXT_CHARS``, so "now
    make it a thread and keep every word" after a long paste copies all of it, not its
    first 500, while older pastes stay short (each one cost every later turn's
    planner up to 15K characters). The kept-words check reads every earlier message
    whole on its own (``earlier_user_messages``).
    """
    turns: list[str] = []
    long_kept = False
    for role, text in _conversation_turns(session, exclude_invocation_id, photos=True, settings_asks=settings_asks):
        limit = TAIL_TEXT_CHARS
        if role == "User" and not long_kept and len(text) > TAIL_TEXT_CHARS:
            limit, long_kept = user_chars, True
        turns.append(f"{role}: {text[:limit]}")
        if len(turns) >= max_turns:
            break
    if not turns:
        return NO_PRIOR_CONVERSATION
    return "\n".join(reversed(turns))


def build_cited_sources_digest(state: Any, max_sources: int = 12) -> str:
    """Compact list of web sources the assistant cited EARLIER in this conversation.

    ``web_search`` records each turn's sources into session state
    (``record_web_sources``: ``_kb_sources`` for the current turn, flushed into
    ``_kb_sources_log`` at the start of every turn by ``domain_entry_node``; the
    keys keep their historical names). Those sources are shown
    to the user as a "Sources" pill but are NOT otherwise replayed to the model —
    ``build_conversation_tail`` only keeps text. So on a follow-up like "where did
    you get this? send me the link" the model has no idea what it pulled before
    and would re-search needlessly.

    This digest surfaces them (deduped by ``source_id`` across the whole
    conversation, oldest first) so the agent can attribute a prior claim
    WITHOUT searching again. Returns ``""`` when nothing has been cited yet
    (so we never inject an empty block).
    """
    log = state.get("_kb_sources_log") or []
    current = state.get("_kb_sources") or []
    seen: set[str] = set()
    lines: list[str] = []
    for entry in [*log, {"sources": current}]:
        for s in entry.get("sources") or []:
            if not isinstance(s, dict):
                continue
            sid = s.get("source_id")
            if not sid or sid in seen:
                continue
            seen.add(sid)
            title = (s.get("title") or "").strip() or "(untitled source)"
            url = s.get("url")
            lines.append(f'- "{title}" — {url}' if url else f'- "{title}" (no link)')
            if len(lines) >= max_sources:
                break
        if len(lines) >= max_sources:
            break
    if not lines:
        return ""
    body = "\n".join(lines)
    return (
        "## Sources cited earlier in this conversation\n"
        "You already found these in previous answers. If the user asks where a fact "
        "came from, to link the source, or which page you used, answer from THIS list "
        "(give the title and link) and do NOT search again to re-attribute something "
        "you already said.\n"
        f"{body}"
    )


def build_posts_check_digest(state: Any) -> str:
    """One recent same-account get_my_posts outcome, without any post content."""
    check = state.get("_last_posts_check")
    if not isinstance(check, dict) or not state.get("social_connection_id"):
        return ""
    if str(check.get("connection_id")) != str(state["social_connection_id"]):
        return ""
    try:
        checked_at = datetime.fromisoformat(check["ts"].replace("Z", "+00:00"))
        if checked_at.tzinfo is None:
            return ""
        checked_at = checked_at.astimezone(timezone.utc)
        age = datetime.now(timezone.utc) - checked_at
    except (KeyError, TypeError, ValueError):
        return ""
    if not timedelta(0) <= age < POSTS_CHECK_MAX_AGE:
        return ""

    account = selected_account_label(check.get("platform"), check.get("username"))
    limit = check.get("limit")
    mode = check.get("mode")
    if mode == "search":
        scope = f"searched up to {limit} saved posts about {check.get('query')!r}"
    elif mode == "by_date":
        date_from, date_to = check.get("date_from"), check.get("date_to")
        if date_from and date_to:
            span = f"from {date_from} to {date_to}"
        elif date_from:
            span = f"from {date_from}"
        else:
            span = f"up to {date_to}"
        scope = f"checked up to {limit} saved posts dated {span}"
    else:
        scope = f"checked up to {limit} most recent saved posts"
    total = check.get("total_available")
    total = f" (of {total} stored posts in total that match)" if isinstance(total, int) else ""
    return (
        "## Earlier own-post check in this chat\n"
        f"Earlier in this chat ({checked_at:%H:%M} UTC) you {scope} for {account}: "
        f"found {check.get('count')}{total}. "
        "These are the posts Postory has saved for that account, not everything "
        "on the platform. Rely on this check when asked about that answer, in plain words "
        "with no tool or parameter names; check again only for a fresh result."
    )


def build_consultant_payload(state: Any) -> str:
    """Input text for the consultant agent: prior-sources digest + conversation + message.

    The posts-mode CONSULT ``_branch_payload`` builds it; this prepends the
    cited-sources digest when there is one.
    """
    message = state.get("_turn_message", "")
    conversation = "Recent conversation:\n" + state.get("_turn_tail", "(no prior conversation)")
    base = f"{conversation}\n\nUser message: {message}"
    digests = [d for d in (build_posts_check_digest(state), build_cited_sources_digest(state)) if d]
    prefix = "\n\n".join(digests)
    return f"{prefix}\n\n{base}" if digests else base


def build_posts_consult_payload(state: Any) -> str:
    """Consultant payload for the POSTS domain (consultant / studio_reply): the same
    digest + conversation + message, preceded by the posts on the board so the agent
    can discuss, compare and give feedback on them."""
    board = build_posts_summary(state, every_part=True) if state.get("posts") else (
        "(none — no post has been written in this project yet. Never refer to a draft, "
        "'your post' or its hook as if one exists. If the user asks to change one, "
        "say nothing has been written yet and ask them to paste the text or give "
        "a topic and say 'write it'.)"
    )
    return f"Posts on the board:\n{board}\n\n{build_consultant_payload(state)}"


#: Characters of a post body the truncated summary shows.
PREVIEW_CHARS = 150

# How to read the listing. Without a length a reply agent asked "which is
# shortest?" compared 150-char previews and named the wrong post; and it cited the
# internal "[2]" index, which the user's cards never show.
_POSTS_LEGEND_SHARED = (
    "[n] is the post's position, counted from 1: the user sees these posts as cards in this "
    "order, with no [n] label. chars = the post's length as its platform counts it "
    "(X: weighted count); a thread gives each part's length and the total. With two or more "
    "posts, the 'By length' line at the end ranks them by that length (a thread by its total), "
    "shortest first: answer a length question from it."
)
_POSTS_LEGEND = (
    f"{_POSTS_LEGEND_SHARED} The text after ':' is only the first {PREVIEW_CHARS} characters "
    "(of a thread, its first part); '…' marks where it is cut."
)
_POSTS_LEGEND_FULL = f"{_POSTS_LEGEND_SHARED} Each post's full text follows."
# The reply agents' listing: a thread listed by its first part only, with no '…'
# when that part was short, read as the whole thread — after "remove part 4" the reply
# named the wrong part as removed. Every part is listed, each cut like a post.
_POSTS_LEGEND_PARTS = (
    f"{_POSTS_LEGEND_SHARED} The text after ':' (of a thread, after each 'part n:') is only "
    f"the first {PREVIEW_CHARS} characters; '…' marks where it is cut, and 'not shown' names "
    "the parts this listing leaves out."
)
#: Characters of thread-part previews the reply agents' listing holds after each thread's
#: first part, across the board; the parts past it are named as not shown.
PART_PREVIEWS_CHARS = 8_000


#: The reply agents' rule for talking about the board (studio_reply, the Post assistant).
BOARD_REPLY_RULES = """- The user sees the posts on the board as cards in the listed order, with no [n] label:
  name a post by its position in words ("the second post") or its opening words, never
  "[2]" or "post [2]".
- Judge a post's length by its chars count, never by its preview. When an answer needs
  text the listing cuts off ('…') or a part it does not show, say you see only part of it
  rather than guess.
- What a post or a thread holds now is the listing, never what the conversation says was
  changed, added or removed."""


#: The reply agents' rule for a requested text that is not a social post (studio_reply,
#: the Post assistant). The router sends these to the reply agent and promises the text
#: in the reply (routing.py, NOT A SOCIAL POST); one copy here so the two cannot drift.
NOT_A_POST_RULES = """- A text that is not a social post — an appeal or report to a platform, a support
  email, a DM, a bio or profile description, a cover letter — when the user asks for one or
  says their text is one: write it out in full in the reply, ready to send. It is not a
  post: never refuse it, never answer with only an outline, and it is not added to the board.
- Never put a bracketed blank in it ([@handle], [reason], [date], [your name]) — the user
  asked you to write it, not to fill a form. Fill every detail you know: the connected
  account's handle and network (the per-turn block), and what the user said anywhere in
  this chat. A detail only the user knows (what the notice said, a date, their name): word
  that part so it needs none ("my account was suspended without a stated reason"); after
  the text you may ask ONE short question for a fact that would make it stronger — none
  when the user said they don't know it. Never invent such a fact.
- Only when the user says they already gave you the details in another chat, and this chat
  does not hold them: say in one line that you see only this chat, not their other chats
  (those are in the Chats list), and write the text from what you know.
- Asked again for the text ("can you write it for me"): write it out complete from what
  you have — never the same version again, never a template.
- Only the user's own words make a text one of these: pasted text that thanks, praises or
  answers someone else (an @handle, a named person) with no such words is post material."""


def _preview(text: str) -> str:
    return f"{text[:PREVIEW_CHARS]}…" if len(text) > PREVIEW_CHARS else text


def _part_lines(parts: list[str], budget: list[int]) -> str:
    """Each part of a thread on its own line, cut like a post. Part 1 is always shown;
    the others spend ``budget`` (the board's, shared by its threads) and, once it is
    spent, are named as not shown."""
    lines, hidden = [f"    part 1: {_preview(parts[0])}"], []
    for j, part in enumerate(parts[1:], 2):
        shown = _preview(part)
        if hidden or budget[0] < len(shown):
            hidden.append(j)
            continue
        budget[0] -= len(shown)
        lines.append(f"    part {j}: {shown}")
    if hidden:
        lines.append(f"    parts {', '.join(map(str, hidden))}: not shown")
    return "\n".join(lines)


def _title_lines(state: Any, post: Any) -> list[str]:
    """The post's title and tags where its network's post carries one."""
    from app.agents.graph.pipeline.network_titles import title_lines

    return title_lines(state, post)


def build_posts_summary(
    state: Any, full_text: bool = False, structure_only: bool = False, every_part: bool = False,
) -> str:
    """Compact active-posts listing for router/planner inputs.

    ``full_text=False`` truncates each post for routing decisions;
    ``full_text=True`` includes complete texts (edit planners must work from
    state, never chat history — the user may have edited posts in the UI).

    ``structure_only=True`` (for intent routers only) omits *all* post body text
    and thread parts entirely. The router only needs counts, IDs, thread markers,
    and the [SELECTED] flag to decide branch; actual content would leak "substance"
    from old posts into classification and cause misroutes like "remove this post"
    being seen as CREATE because the post text contains a story.

    ``every_part=True`` (the reply agents, ``build_posts_consult_payload``) lists each
    part of a thread, cut like a post, within ``PART_PREVIEWS_CHARS``.
    """
    from app.agents.shared.selection import selected_ids

    posts = state.get("posts", [])
    selected_id = state.get("selected_post_id")
    several = selected_ids(state) if not selected_id else []

    lines = []
    if len(several) > 1:
        lines.append(f"Selected posts: {', '.join(several)}")
        lines.append("CRITICAL: A message that names no post applies ONLY to these selected posts, every one of them (edits, regenerate, translate, delete, drafts, etc.); \"them\" and \"all of it\" mean them alone. A message naming another post to change — by its number, place or topic — is about THAT post; the selected ones too only when the message names them as well. A post named only as a model or source is not changed.")
    elif selected_id:
        lines.append(f"Selected post: {selected_id}")
        lines.append("CRITICAL: A message that names no post applies ONLY to this selected post (edits, regenerate, translate, delete, drafts, etc.); \"it\" and \"all of it\" mean it alone. A message naming another post to change — by its number, place or topic — is about THAT post; the selected one too only when the message names it as well (\"both\", \"all my posts\", \"this one and post 2\"). A post named only as a model or source (\"make this one match post 2\") is not changed.")
    else:
        lines.append("Selected post: none")
        lines.append("No selection — a message that names no post applies to all posts or new creation.")

    if not posts:
        lines.append("No active posts.")
        return "\n".join(lines)

    lines.append(f"Active posts ({len(posts)}):")
    if not structure_only:
        lines.append(_POSTS_LEGEND_FULL if full_text else _POSTS_LEGEND_PARTS if every_part
                     else _POSTS_LEGEND)
    budget = [PART_PREVIEWS_CHARS]
    lengths: list[tuple[int, int]] = []  # (total chars, position)
    for i, post in enumerate(posts, 1):
        post_id = post.get("id", "???")
        model = normalize_model_slug(post.get("model")) or "unknown"
        marker = " [SELECTED]" if post_id == selected_id or post_id in several else ""
        if post.get("translated_from"):
            marker += (
                f" [TRANSLATION from={post['translated_from']}"
                f" language={post.get('translation_language', 'unknown')}]"
            )
        parts = post.get("parts")
        platform = counting_platform(content_platform_for_turn(state, post))
        if parts and len(parts) > 1:
            if structure_only:
                lines.append(f"[{i}] id={post_id} model={model} THREAD ({len(parts)} parts){marker}")
                continue
            sizes = [post_length(platform, p) for p in parts]
            lengths.append((sum(sizes), i))
            head = (
                f"[{i}] id={post_id} model={model} THREAD ({len(parts)} parts) "
                f"chars={'+'.join(map(str, sizes))} (total {sum(sizes)}){marker}"
            )
            if full_text:
                body = "\n".join(f"    part {j}: {p}" for j, p in enumerate(parts, 1))
                lines.append(f"{head}\n{body}")
            elif every_part:
                lines.append(f"{head}\n{_part_lines(parts, budget)}")
            else:
                lines.append(f"{head}: {_preview(parts[0])}")
            lines += _title_lines(state, post)
        else:
            if structure_only:
                lines.append(f"[{i}] id={post_id} model={model}{marker}")
            else:
                text = post.get("post") or ""
                shown = text if full_text else _preview(text)
                size = post_length(platform, text)
                lengths.append((size, i))
                lines.append(f"[{i}] id={post_id} model={model} chars={size}{marker}: {shown}")
                lines += _title_lines(state, post)

    if len(lengths) > 1:
        # Ordered here, not by the model: comparing close counts it named the wrong
        # post first. Ties keep card order.
        ranked = ", ".join(f"[{i}] {size}" for size, i in sorted(lengths))
        lines.append(f"By length, shortest first: {ranked}")

    return "\n".join(lines)


def build_config_summary(state: Any) -> str:
    """Minimal session config line(s) for router/planner inputs."""
    platform = state.get("social_connection_platform") or "none"
    username = state.get("social_connection_username")
    account = f"@{username} ({platform})" if username else "not connected"
    return (
        f"Account: {account}\n"
        f"Languages: {get_config_list(state, 'language')}\n"
        f"Post format: {get_post_type_display(state)}"
    )
