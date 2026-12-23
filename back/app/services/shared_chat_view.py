"""The public, read-only view of a chat behind ``/share/<token>``.

It reads the chat as its owner's own page does (the same event parser, board and card reads),
then builds ``SharedChatResponse`` field by field. An allow-list: a message type, a card kind
or a field not named here is not shown, so a new one stays private until someone adds it.

Never shown: thoughts, tool calls, errors, an unsent message, archived posts, plans, offers,
refusals, prices, settings (but what a post's own card prints: ``post_public_look``) and instruction changes, connector calls, drafted replies to
comments, account data the agent read, a document's text, any id.

* :func:`read` — the answer, or None when the chat is gone.
* A link of ours whose token is the whole access (a post's preview, a client's approval page, a
  public chat) loses its token in every text of the answer, a post's and a prompt's too
  (:func:`_closed`): an approval link would let any guest approve or comment.
* A library file, or a picture, clip or sound of a connector's, that a reply shows by its ref is
  resolved as the owner (``sessions/media_refs.resolve``) and renamed to an opaque ref of this
  answer. A connector's other links (a document, a signed download) are not given: the address may
  be the access itself.
* One database connection at a time: a guest's read must not hold one while it waits for another.
"""

from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any, Iterable, Optional
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy.orm import Session

from app.config import settings
from app.schemas.session import ActionCard, ChatMessage, MessageType, SessionDetailResponse, SessionPost
from app.schemas.shared_chat import (
    SharedChatAccount,
    SharedChatAction,
    SharedChatDelivery,
    SharedChatDocument,
    SharedChatFile,
    SharedChatMedia,
    SharedChatMessage,
    SharedChatPage,
    SharedChatPost,
    SharedChatResponse,
    SharedChatSource,
)

#: The receipts a guest reads; any other action is not shown.
_ACTIONS = frozenset({
    "draft_saved", "scheduled", "queued", "moved", "cancelled", "archived", "restored", "opened",
})
_DELIVERY_STATUS = {"completed": "published", "failed": "failed"}
#: The most refs resolved for one chat (each is a query).
_MAX_FILES = 100
#: A markdown link or image whose target is a ref: a connector's:2`` or a library file id.
_REF_LINK = re.compile(
    r"\]\(\s*<?("
    r"[0-9a-fA-F]{8}:\d{1,2}"
    r"|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
    r")>?(?=[\s)])"
)

#: Our own links that open by their token alone, ``/p/``, ``/r/`` and ``/share/``, and their API reads
#: (``log_sanitizer``'s rule): on our host, or a bare path outside another site's address.
_TOKEN_PATH = r"(?:/+(?:p|r|share)/+|/+api/public/(?:share|review|chat)/+)"
_TOKEN = r"[A-Za-z0-9_%-]{22,}"
_OUR_LINK = re.compile(
    r"((?<![\w-])(?:[\w-]+\.)*(?:postory\.io|" + re.escape(urlsplit(settings.frontend_url).hostname or "postory.io")
    + r")(?::\d+)?" + _TOKEN_PATH + ")" + _TOKEN, re.IGNORECASE)
_BARE_LINK = re.compile(
    r"(?P<address>https?://[^\s<>()\[\]\"'`]+)|(?P<path>(?<!\w)" + _TOKEN_PATH + ")" + _TOKEN, re.IGNORECASE)


def _without_tokens(text: str) -> str:
    return _BARE_LINK.sub(lambda m: m["address"] or f"{m['path']}…", _OUR_LINK.sub(r"\1…", text))


def _closed(value: Any) -> Any:
    """The answer with every string in it through :func:`_without_tokens`: no field is left to remember."""
    if isinstance(value, str):
        return _without_tokens(value)
    if isinstance(value, dict):
        return {key: _closed(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_closed(item) for item in value]
    return value


async def read(user_id: UUID, session_id: str) -> Optional[SharedChatResponse]:
    """The chat ``session_id`` of ``user_id`` as a guest reads it, or None when it is gone."""
    from app.services.adk_session import get_session
    from app.services.images.chat_turn import shown
    from app.services.loop_safe_locks import run_off_loop
    from app.services.sessions.board_view import read_board
    from app.services.sessions.detail import _attach_kb_sources, build_session_detail
    from app.services.sessions.image_offers import read_image_offers
    from app.services.sessions.messages import events_to_messages

    session = await get_session(user_id, session_id)
    if session is None or not is_shareable(session.state):
        return None
    messages, latest_post = events_to_messages(session.events, session_id=session_id)
    state = await run_off_loop(shown, session_id, session.state)
    detail = build_session_detail(
        session_id, state, _attach_kb_sources(messages, state), latest_post,
        board=await run_off_loop(read_board, state),
        image_offers=await run_off_loop(read_image_offers, state),
    )
    return await run_off_loop(_build, user_id, session_id, str(state.get("session_name") or ""), detail)


def is_shareable(state: Any) -> bool:
    """A Postory Agent chat. A legacy Account Assistant one (its product left Postory) holds
    account-health data and is never listed, so it is never shared either."""
    return (state.get("surface") or "posts") != "assistant"


def _build(user_id: UUID, session_id: str, title: str, detail: SessionDetailResponse) -> SharedChatResponse:
    from app.database import SessionLocal
    from app.models.social_connection import SocialConnection
    from app.services.sessions.publish_outcomes import read_publish_outcomes

    # Opens its own session, so it runs before this one takes a connection.
    outcomes = read_publish_outcomes(user_id, detail.messages)
    db = SessionLocal()
    try:
        connections = {
            str(c.id): c for c in db.query(SocialConnection).filter(SocialConnection.user_id == user_id)
        }
        view = _View(db, user_id, session_id, connections, detail, outcomes)
        answer = SharedChatResponse(
            title=title.strip(),
            messages=view.messages(detail.messages),
            posts=[view.post(number, post) for number, post in enumerate(detail.posts, start=1)],
        )
        return SharedChatResponse.model_validate(_closed(answer.model_dump()))
    finally:
        db.close()


class _View:
    def __init__(self, db: Session, user_id: UUID, session_id: str, connections: dict, detail: SessionDetailResponse,
                 outcomes: Iterable[Any]):
        self.db = db
        self.user_id = user_id
        self.session_id = session_id
        self.connections = connections
        self.numbers = {post.id: n for n, post in enumerate(detail.posts, start=1)}
        self.refs, self.files = self._files(detail.messages)
        self.drawn = {
            str(card.generation.id) for m in detail.messages for card in m.cards or []
            if card.kind == "image" and card.generation is not None
        }
        self.outcomes = self._outcomes(outcomes)
        self.live = self._live_rows(detail.messages)

    # --- messages ---------------------------------------------------------- #
    def messages(self, messages: Iterable[ChatMessage]) -> list[SharedChatMessage]:
        out: list[SharedChatMessage] = []
        for message in messages:
            if message.type == MessageType.user:
                shared = self._user(message)
            elif message.type == MessageType.agent:
                shared = self._agent(message, message.content)
            elif message.type == MessageType.post and message.generated_post is not None:
                shared = self._agent(message, message.generated_post.post)
            else:
                continue
            if any((shared.content.strip(), shared.media, shared.documents, shared.page, shared.actions)):
                out.append(shared)
        return out

    def _user(self, message: ChatMessage) -> SharedChatMessage:
        media = [
            SharedChatMedia(
                kind=photo.media_type, url=photo.url, width=photo.width, height=photo.height,
                seconds=photo.seconds, name=photo.name if photo.media_type == "audio" else None, number=photo.n,
            )
            for photo in message.attachments or []
        ]
        sent = {item.url for item in media}
        if message.image_request is not None:
            media += [
                SharedChatMedia(kind="image", url=ref.url, number=ref.n)
                for ref in message.image_request.references if ref.url and ref.url not in sent
            ]
        capture = message.capture
        page = SharedChatPage(
            title=capture.title, host=_host(capture.url), text=capture.text,
        ) if capture else None
        return SharedChatMessage(
            role="user",
            content=message.content,
            sent_at=message.timestamp,
            media=media,
            documents=[SharedChatDocument(name=d.name, pages=d.pages) for d in message.documents or []],
            page=page,
        )

    def _agent(self, message: ChatMessage, text: str) -> SharedChatMessage:
        used: list[str] = []

        def rename(match: re.Match) -> str:
            ref = match.group(1)
            # One not found keeps an opaque name with no file: the page says it is unavailable.
            name = self.refs.get(ref.lower(), "00000000:0")
            if name in self.files and name not in used:
                used.append(name)
            return f"]({name}"

        content = _REF_LINK.sub(rename, text)
        cards = message.cards or []
        return SharedChatMessage(
            role="agent",
            content=content,
            sent_at=message.timestamp,
            media=[item for card in cards for item in self._card_media(card)],
            files=[self.files[name] for name in used],
            sources=[
                SharedChatSource(title=s.title, url=s.url) for s in message.kb_sources or [] if _host(s.url or "")
            ],
            actions=[action for card in cards if (action := self._action(card)) is not None],
        )

    # --- cards ------------------------------------------------------------- #
    def _card_media(self, card: ActionCard) -> list[SharedChatMedia]:
        """What the card made or saved. A file gone since has no ``url`` (the page says so); one still being
        made, or that failed, is not shown."""
        if card.kind == "image":
            generation = card.generation
            now = card.slide_now
            url = (now.image_url if now else None) or (generation.image_url if generation else None)
            if not url and not _made(generation):
                return []
            placed = card.placed.session_post_id if card.placed else card.carousel_post_id
            return [SharedChatMedia(
                kind="image", url=url or None, number=card.photo_n, made=True, prompt=card.prompt or None,
                on_post=self.numbers.get(placed or ""),
            )]
        if card.kind == "image_offer":
            # Made from the offer's button. One an ``image`` card shows as well is that card's.
            made = card.generation
            if not _made(made) or str(made.id) in self.drawn:
                return []
            return [SharedChatMedia(kind="image", url=made.image_url or None, made=True, prompt=card.prompt or None)]
        # A clip made from the agent's offer stays on the offer's card (``sessions/video_offers``).
        if card.kind in ("video", "video_offer") and card.video is not None and (
                card.video.url or _made(card.video.generation)):
            video = card.video
            placed_on = next((self.numbers[p.session_post_id] for p in video.placed_on
                              if p.session_post_id in self.numbers), None)
            return [SharedChatMedia(
                kind="video", url=video.url or None, poster_url=video.poster_url if video.url else None, width=video.width, height=video.height,
                seconds=video.duration_seconds, number=video.video_n, made=True, prompt=video.prompt or None,
                on_post=placed_on,
            )]
        if card.kind == "media_saved":
            return [
                SharedChatMedia(
                    kind=f.media_type, url=f.url or None, width=f.width, height=f.height, seconds=f.duration_seconds,
                    name=f.name, number=f.photo_n or f.audio_n,
                )
                for f in card.saved_files if f.media_type in ("image", "video", "audio")
            ]
        return []

    def _action(self, card: ActionCard) -> Optional[SharedChatAction]:
        if card.kind == "publish_status":
            deliveries = [
                self.outcomes[i] for i in [*card.task_ids, *card.scheduled_post_ids] if i in self.outcomes
            ]
            return SharedChatAction(
                action="published", on_post=self._number(card), deliveries=deliveries,
                accounts=self._accounts(card.connection_ids),
            )
        if card.kind != "receipt" or card.action not in _ACTIONS:
            return None
        return SharedChatAction(
            action=card.action, current=card.current, at=card.current_at or card.at, on_post=self._number(card),
            accounts=self._accounts(card.connection_ids),
            deliveries=[self.live[i] for i in card.scheduled_post_ids if i in self.live],
        )

    def _number(self, card: ActionCard) -> Optional[int]:
        return self.numbers.get(card.session_post_id or "")

    def _accounts(self, ids: Iterable[str]) -> list[SharedChatAccount]:
        return [_account(self.connections[str(i)]) for i in ids if str(i) in self.connections]

    # --- posts ------------------------------------------------------------- #
    def post(self, number: int, post: SessionPost) -> SharedChatPost:
        """A board post as its card shows it: the board's text, its media by part position."""
        from app.services.post_plan import network_settings_for
        from app.services.post_share_links import account_view, media_rows, plain_part
        from app.services.post_variants import draft_target_ids, effective_post_parts
        from app.services.threads_util import get_thread_parts_media

        texts = post.parts or [post.post]
        shape = SimpleNamespace(
            content=texts[0],
            segments=[SimpleNamespace(position=i, content=text) for i, text in enumerate(texts[1:], start=1)],
            social_connection_id=post.social_connection_id,
            per_connection_settings=post.per_connection_settings,
        )
        row = self._row(post)
        by_part = [ids for _, ids in get_thread_parts_media(self.db, row)] if row is not None else []
        media = media_rows(self.db, row, [i for ids in by_part for i in ids]) if row is not None else {}

        def plan(parts: list[str], conn=None) -> list:
            planned = [plain_part(text, by_part[i] if i < len(by_part) else []) for i, text in enumerate(parts)]
            if planned and conn is not None:
                planned[0].network_settings = network_settings_for(shape, conn)
            return planned

        targets = [self.connections[i] for i in draft_target_ids(shape, self.connections)]
        views = [account_view(self.db, conn, plan(effective_post_parts(shape, conn), conn), media) for conn in targets]
        return SharedChatPost(number=number, accounts=views or [account_view(self.db, None, plan(texts), media)])

    def _row(self, post: SessionPost):
        """The owner's post the card reads its media from (the web's ``cardMediaPostId``), else its others."""
        from app.models.post import Post

        placed = post.placement.post_id if post.placement else None
        ids = [post.saved_draft_id, placed, post.db_post_id]
        if post.placement is not None and post.placement.state == "published":
            ids.reverse()
        for raw in ids:
            key = _uuid(raw)
            row = self.db.query(Post).filter(Post.id == key, Post.user_id == self.user_id).one_or_none() if key else None
            if row is not None:
                return row
        return None

    # --- reads ------------------------------------------------------------- #
    def _files(self, messages: Iterable[ChatMessage]) -> tuple[dict[str, str], dict[str, SharedChatFile]]:
        """``{ref: its opaque name}`` and ``{opaque name: file}`` for the refs the replies show."""
        from app.services.sessions.media_refs import resolve

        refs = list(dict.fromkeys(
            ref.lower() for m in messages if m.type == MessageType.agent for ref in _REF_LINK.findall(m.content)
        ))[:_MAX_FILES]
        names: dict[str, str] = {}
        files: dict[str, SharedChatFile] = {}
        for n, item in enumerate(resolve(self.db, self.user_id, self.session_id, refs) if refs else [], start=1):
            if not _host(item["url"]) or (":" in item["ref"] and item["kind"] == "link"):
                continue
            name = f"{n:08x}:0"
            names[item["ref"]] = name
            files[name] = SharedChatFile(
                ref=name, url=item["url"], kind=item["kind"], host=item["host"], name=item.get("name"),
            )
        return names, files

    def _outcomes(self, outcomes: Iterable[Any]) -> dict[str, SharedChatDelivery]:
        return {
            o.task_id: self._delivery(
                o.connection_id, o.platform, o.platform_username,
                _DELIVERY_STATUS.get(o.status, "publishing"), None if o.platform_deleted else o.permalink,
            )
            for o in outcomes
        }

    def _live_rows(self, messages: Iterable[ChatMessage]) -> dict[str, SharedChatDelivery]:
        """The deliveries of the chat's receipts that have gone out since."""
        from app.models.scheduled_post import ScheduledPost
        from app.services.sessions.publish_outcomes import _row_outcome
        from app.services.scheduled_posts_serialize import prime_platform_deleted

        ids = {
            key for m in messages for card in m.cards or [] if card.kind == "receipt"
            for i in card.scheduled_post_ids if (key := _uuid(i))
        }
        if not ids:
            return {}
        rows = self.db.query(ScheduledPost).filter(
            ScheduledPost.user_id == self.user_id, ScheduledPost.id.in_(ids), ScheduledPost.status == "published",
        ).all()
        prime_platform_deleted(self.db, rows)
        outcomes = [_row_outcome(row) for row in rows]
        return {
            o.task_id: self._delivery(
                o.connection_id, o.platform, o.platform_username, "published",
                None if o.platform_deleted else o.permalink,
            )
            for o in outcomes
        }

    def _delivery(self, connection_id, platform, handle, status: str, url: Optional[str]) -> SharedChatDelivery:
        from app.services.publish_failure_alert import handle_prefix_of

        conn = self.connections.get(str(connection_id))
        account = _account(conn) if conn is not None else SharedChatAccount(
            platform=platform or None, handle=handle, handle_prefix=handle_prefix_of(platform))
        return SharedChatDelivery(account=account, status=status, url=url if _host(url or "") else None)


def _account(conn) -> SharedChatAccount:
    from app.services.publish_failure_alert import handle_prefix_of

    return SharedChatAccount(
        platform=conn.platform,
        handle=conn.platform_username,
        display_name=conn.platform_display_name,
        avatar_url=conn.platform_avatar_url,
        verified_type=conn.verified_type,
        handle_prefix=handle_prefix_of(conn.platform),
    )


def _made(generation: Any) -> bool:
    return generation is not None and generation.status == "succeeded"


def _uuid(value: Any) -> Optional[UUID]:
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


def _host(url: str) -> str:
    """The site of an http(s) address, else empty."""
    try:
        parts = urlsplit(url)
        return (parts.hostname or "").removeprefix("www.") if parts.scheme in ("http", "https") else ""
    except ValueError:
        return ""


__all__ = ["is_shareable", "read"]
