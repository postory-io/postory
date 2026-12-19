"""What the Postory Agent's chats hold of a YouTube channel as data.

A chat's state (``sessions.state``) and its turns (``events.event_data``) keep copies of the
channel's handle and picture, and tool results name it and link its videos. On a Disconnect or
a dead grant they go (privacy §14k), and while it is connected each goes before it is 30 days
old (``youtube_data.sweep_one``; every send writes the chat's account afresh), as ``mcp_call_log`` does (``youtube_data.forget_call_log``):

- an object of the channel (it carries the connection's id, sits under it as a key, or says
  ``platform: youtube`` with one of its names) loses its name, picture and links;
- a field Postory filled (``_IDENTITY``, ``_HANDLE_LISTS``) that labels it ("YouTube @handle")
  ("@handle · YouTube") reads "your YouTube channel", and one that links one of its videos is emptied;
- a reply of the assistant (``CONVERSATION_AUTHORS``), the digest of the last turns it answered
  from (``_TAILS``) and the results it told (``_LEDGER``) lose the links and ids of its videos, the channel's own id and its picture's
  URL at any size (``picture_path``), matched by those stored values alone; a video YouTube no
  longer has loses them when its ids go (``links_only``).
  They lose its names too: each stored name (or a label or link of it), by its exact text, case and
  all, reads "your YouTube channel" (a link is removed). That deletes a stored value and decides
  nothing from words. A name another account of the user has is that account's and
  stays. One no text can be told from (``can_be_told``) is never stored (``youtube.fetch_channel``);
- so does the chat agent's memory, ADK's summary of the earlier turns (``actions.compaction``, whoever its event's author).

A channel renamed, or given another picture, loses its old ones in the same way (``youtube_data.forget_old_names``,
``still``: what it holds now stays).

A turn that was running writes its reply after this commits, when no row holds the ids any more:
``forget`` queues itself once again for ``REPEAT_SECONDS`` later (``tasks/youtube_data.repeat_chat_forget``).

Every other string is the user's or the model's own words (a message, a draft's text, a step of the writers):
it stays until they delete the chat or the account. ADK owns both tables: ``state`` is ``json`` on a new database,
``jsonb`` on an older one (``lifecycle._cleanup_session_state``). A session is cleared under
ADK's own row lock from what the lock shows. Its revision marker (``update_time``) stays, as
``_cleanup_session_state`` leaves it: an append takes the same lock and merges only its own keys,
so nothing is lost, while a moved marker fails the turn of a run that loaded the chat before this
commits (ADK's Runner does not reload).
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from datetime import datetime
from types import SimpleNamespace
from typing import Any, Iterable
from urllib.parse import urlsplit
from uuid import uuid4

from sqlalchemy import event as sa_event
from sqlalchemy import or_, text
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection

logger = logging.getLogger(__name__)

PLATFORM = "youtube"
#: The repeat runs this long after: past any turn running at the commit (``turn_worker.turn``:
#: 10 minutes at most), under the broker's one-hour visibility timeout.
REPEAT_SECONDS = 1800
#: What ``_Channel`` and ``forget`` read of a connection: all the repeat carries of it, sealed.
_CARRIED = ("id", "user_id", "platform", "platform_user_id", "platform_username", "platform_display_name",
            "platform_avatar_url")
#: ``Session.info``: the repeats to queue once this transaction commits, and whether its listeners are on.
_PENDING, _HOOKED = "youtube_chats.pending", "youtube_chats.hooked"
#: Keys that name or picture an account, or link to its posts, in an object of that account.
_IDENTITY = frozenset({
    "username", "handle", "display_name", "avatar_url", "account", "account_handle", "platform_user_id",
    "platform_username", "platform_display_name", "platform_avatar_url", "social_connection_username",
    "social_connection_avatar_url", "permalink", "url", "post_url", "platform_post_url",
})
_ID_KEYS = ("id", "connection_id", "social_connection_id", "account_id")
_PLATFORM_KEYS = ("platform", "network", "social_connection_platform")
#: Keys of a ready account label.
_LABELS = frozenset({"account", "label", "account_label", "default_account"})
_FIELDS = _IDENTITY | _LABELS
#: Lists of account handles and labels (a planned action's parameters).
_HANDLE_LISTS = frozenset({"handles", "accounts"})
#: State keys holding the chat's last turns as the agent read them, rebuilt each turn.
_TAILS = frozenset({"_turn_tail", "_turn_tail_full"})
#: The results of the turn's actions, as the reply tells them (``agent_v2/executor.LEDGER_KEY``).
_LEDGER, _LEDGER_TEXT = "_v2_ledger", "text"
#: What stands in a reply where a link was.
REMOVED = "(link removed)"
#: Letters of the scripts written without spaces or case (Hebrew to Lao, Burmese, Khmer, kana, Han, Hangul): a
#: name beside one is no part of a longer word.
_UNSPACED = ("\u0590-\u0eff\u1000-\u109f\u1100-\u11ff\u1780-\u17ff\u3005-\u30ff\u3130-\u318f\u31f0-\u31ff"
             "\u3400-\u9fff\uac00-\ud7af\U00020000-\U0003ffff")


def can_be_told(name: str | None) -> bool:
    """Whether a name in a text can be told from the text: two visible characters, one a letter or digit, and
    not the network's own name."""
    seen = "".join(c for c in name or "" if unicodedata.category(c)[0] not in "CMZ").lstrip("@")
    return len(seen) > 1 and any(c.isalnum() for c in seen) and seen.casefold() != PLATFORM


def picture_path(url: str | None) -> str | None:
    """What every size and host of one YouTube picture shares: its path without the size
    ("…/ytc/AIdro_x" of "https://yt3.ggpht.com/ytc/AIdro_x=s88-c"). None for no URL of a picture."""
    try:
        path = urlsplit(url or "").path.split("=")[0] if "://" in (url or "") else ""
    except ValueError:  # a title like "http://["
        return None
    return path if len(path) > 1 else None


class _Channel:
    """One channel's structured marks, and the walk that drops them from a JSON value."""

    def __init__(self, connection: SocialConnection, video_ids: Iterable[str], shared: set[str], *,
                 links_only: bool = False, still: set[str] | None = None):
        from app.services.networks.registry import own_account_words

        self.id = "" if links_only or still is not None else str(connection.id)
        #: What a channel that lives on holds now (its names, picture, id): none of it goes.
        still = still or set()
        self.still = {form for value in still for form in (value, f"@{value.lstrip('@')}")}
        self.words = own_account_words(PLATFORM) or "your YouTube channel"
        names = {n for n in (connection.platform_username, connection.platform_display_name)
                 if n and n not in still and not links_only}
        self.names = {form for n in names for form in (n, f"@{n.lstrip('@')}")}
        #: Names no other account of the user has: one of these alone is this channel.
        self.own_names = {n for n in self.names if n.lstrip("@").casefold() not in shared}
        self.video_ids = {v for v in video_ids if v}
        self.pictures = set() if links_only else (
            {picture_path(connection.platform_avatar_url)} - {picture_path(value) for value in still} - {None})
        labels = "|".join(re.escape(label) for label in sorted(self._labels(connection, names), key=len, reverse=True))
        self._label = re.compile(rf"(?<![\w@.])(?:{labels})(?![\w.\-])")
        #: Every id of the channel a reply may carry, bare or in a link.
        self.ids = self.video_ids | {i for i in (connection.platform_user_id,) if i and i not in still and not links_only}
        pictures = [rf"(?<=\w){re.escape(path)}(?![\w-])" for path in self.pictures]
        ids = "|".join([*([rf"(?<![\w-])(?:{'|'.join(re.escape(i) for i in sorted(self.ids))})(?![\w-])"]
                          if self.ids else []), *pictures])
        name, self._name = self._names_in_words(connection)
        target = "|".join(one for one in (ids, name) if one)
        self._markdown = re.compile(
            rf"!?\[([^\[\]]*)\]\([^()\s]*(?:{target})[^()\s]*(?:\s+\"[^\"]*\")?\)") if target else None
        self._link = re.compile(rf"[^\s\"'<>()\[\]*`|]*(?:{ids})[^\s\"'<>()\[\]*`|]*") if ids else None
        videos = "|".join([*(re.escape(v) for v in sorted(self.video_ids)), *pictures])
        self._video = re.compile(rf"[^\s\"'<>()]*(?:{videos})[^\s\"'<>()]*") if videos else None

    @staticmethod
    def _labels(connection: SocialConnection, names: set[str]) -> set[str]:
        """Every label Postory writes of the channel, by the formatters that write them:
        "@handle · YouTube" (AI apps) and "YouTube @handle" (the agent's tools)."""
        from app.mcp.default_account import label, label_for
        from app.services.studio_publish import _account_label

        made = {label(connection), _account_label(connection)}
        for name in names:
            made |= {label_for(PLATFORM, name), f"{PLATFORM} @{name.lstrip('@')}",  # ``agent_v2/account_reads``
                     _account_label(SimpleNamespace(platform=PLATFORM, platform_username=name.lstrip("@")))}
        return {one for one in made if one and any(name.lstrip("@") in one for name in names)} or {str(connection.id)}

    def _names_in_words(self, connection: SocialConnection) -> tuple[str, re.Pattern | None]:
        """What the channel's own names match in a reply, and the pattern ``words_of`` replaces: a
        link by a name, a name or label of it, and our own words and what stays, which a name may be part of."""
        own = {n for n in self.own_names if can_be_told(n)}
        if not own:
            return "", None

        def either(words: set[str]) -> str:
            longest_first = "|".join(re.escape(one) for one in sorted(words, key=len, reverse=True))
            w = rf"[^\W{_UNSPACED}]"
            # Alone, or in emphasis (_x_, __x__), whose marks are no part of it.
            return (rf"(?:(?<!{w})(?<!@)(?<!{w}[.\-])(?:{longest_first})(?!{w}|[.\-]{w})"
                    rf"|(?<=(?<![\w@])_)(?:{longest_first})(?=_(?!\w))"
                    rf"|(?<=(?<![\w@])__)(?:{longest_first})(?=__(?!\w)))")

        run, name = r"[^\s\"'<>()\[\]*`|]*", either(own)
        words = either(own | self._labels(connection, own) | {self.words, REMOVED} | self.still)
        return name, re.compile(rf"(?P<link>(?:\w+://{run}|{run}/(?=@)){name}{run})|{words}")

    def marks(self) -> list[str]:
        """What a row naming the channel holds in its JSON text."""
        raw = {self.id, *self.names, *self.ids, *self.pictures} - {""}
        return sorted({m for r in raw for m in (r, json.dumps(r, ensure_ascii=False)[1:-1])})

    def _is_mine(self, node: dict) -> bool:
        if any(str(node.get(key)) == self.id for key in _ID_KEYS if node.get(key)):
            return True
        if not any(node.get(key) == PLATFORM for key in _PLATFORM_KEYS):
            return False
        return any(isinstance(value, str) and value in self.names for key, value in node.items() if key in _IDENTITY)

    def _field(self, value: str) -> str | None:
        """A field Postory filled (``_IDENTITY``): its label of the channel, a link of it."""
        if value in self.video_ids or self._video and self._video.fullmatch(value):
            return None
        return self._label.sub(self.words, value)

    def words_of(self, said: str) -> str:
        """The assistant's own words without a link, id, picture or own name of the channel; a link's
        (a picture's) label stays."""
        def link_gone(found: re.Match) -> str:
            return REMOVED + found[0][len(found[0].rstrip(".,;:!?")):]

        if self._markdown is not None:
            said = self._markdown.sub(lambda m: m[1], said)
        if self._link is not None:
            said = self._link.sub(link_gone, said)
        if self._name is not None:
            kept = {REMOVED, *self.still}
            said = self._name.sub(
                lambda m: link_gone(m) if m["link"] else m[0] if m[0] in kept else self.words, said)
        return said

    def _result(self, done: Any) -> Any:
        done = self.clear(done)
        if not (isinstance(done, dict) and isinstance(done.get(_LEDGER_TEXT), str)):
            return done
        return {**done, _LEDGER_TEXT: self.words_of(done[_LEDGER_TEXT])}

    def reply(self, event: Any) -> Any:
        """An event (changed in place): the text of one the assistant wrote, and of the chat
        agent's memory, through ``words_of``."""
        from app.agents.graph.summaries import CONVERSATION_AUTHORS

        if not isinstance(event, dict):
            return event
        memory = ((event.get("actions") or {}).get("compaction") or {}).get("compacted_content")
        said = event.get("content") if event.get("author") in CONVERSATION_AUTHORS else None
        for content in (said, memory):
            for part in (content or {}).get("parts") or []:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    part["text"] = self.words_of(part["text"])
        return event

    def clear(self, node: Any, *, mine: bool = False) -> Any:
        """``node`` without the channel's data (the same object when it holds none)."""
        if isinstance(node, dict):
            mine = mine or self._is_mine(node)
            return {key: self._entry(key, value, mine) for key, value in node.items()}
        if isinstance(node, list):
            return [self.clear(item) for item in node]
        return node

    def _entry(self, key: str, value: Any, mine: bool) -> Any:
        if key in _TAILS and isinstance(value, str):
            return self.words_of(value)
        if key == _LEDGER and isinstance(value, dict) and isinstance(value.get("done"), dict):
            return {**self.clear(value), "done": {n: self._result(one) for n, one in value["done"].items()}}
        if key in _FIELDS and isinstance(value, str):
            if mine or value in self.own_names:
                return self.words if key in _LABELS else None
            return self._field(value)
        if key in _HANDLE_LISTS and isinstance(value, list):
            return [(self.words if v in self.own_names else self._field(v)) if isinstance(v, str) else self.clear(v)
                    for v in value]
        return self.clear(value, mine=key == self.id)


def forget(db: Session, connection: SocialConnection, video_ids: Iterable[str],
           *, before: datetime | None = None, links_only: bool = False, repeat: bool = True,
           still: set[str] | None = None) -> int:
    """Drop the channel's data from its user's chats (no commit), or only from chats and turns
    last written ``before``, or only the links of ``video_ids``, or all but what a channel that
    lives on holds now (``still``); how many rows. The ids go
    with the caller's commit, so it runs once more after it (``repeat``)."""
    video_ids = set(video_ids)
    if repeat and before is None:
        _repeat_after_commit(db, connection, video_ids, links_only)
    others = db.query(SocialConnection.platform_username, SocialConnection.platform_display_name).filter(
        SocialConnection.user_id == connection.user_id, SocialConnection.id != connection.id)
    shared = {name.lstrip("@").casefold() for pair in others for name in pair if name}
    channel = _Channel(connection, video_ids, shared, links_only=links_only, still=still)
    scope = {"uid": str(connection.user_id), "before": before or datetime.max}
    return _clear_sessions(db, channel, scope) + _clear_events(db, channel, scope)


def _repeat_after_commit(db: Session, connection: SocialConnection, video_ids: set[str], links_only: bool) -> None:
    """Queue ``run_repeat`` if this transaction commits; a rollback drops it (as ``posts/parts`` does)."""
    held = {name: str(getattr(connection, name) or "") for name in _CARRIED}
    if not db.info.get(_HOOKED):
        db.info[_HOOKED] = True
        sa_event.listen(db, "after_commit", lambda session: _queue(session.info.pop(_PENDING, [])))
        sa_event.listen(db, "after_soft_rollback", lambda session, _previous: session.info.pop(_PENDING, None))
    db.info.setdefault(_PENDING, []).append(
        {"channel": held, "video_ids": sorted(video_ids), "links_only": links_only})


def _queue(repeats: list[dict]) -> None:
    for one in repeats:
        try:
            from app.tasks.youtube_data import repeat_chat_forget
            from app.utils.crypto import encrypt_value

            # One try: the caller waits for the broker, and the chats were cleared once already.
            repeat_chat_forget.apply_async(args=[encrypt_value(json.dumps(one))], countdown=REPEAT_SECONDS, retry=False)
        except Exception as exc:  # noqa: BLE001 — the Disconnect is committed
            logger.error("YouTube: the repeat of a chat clearing was not queued (%s)", type(exc).__name__)


def run_repeat(db: Session, sealed: str) -> int:
    """``forget`` once more, by what it knew then, the AI app log and the webhook events (no commit). A channel that
    lives, or is connected again, keeps what it holds now: only its old names, picture and links go."""
    from app.services.connectors.youtube_data import _all_video_ids, clear_call_log
    from app.services.webhooks.events import drop_connection_events
    from app.utils.crypto import decrypt_value

    asked = json.loads(decrypt_value(sealed))
    connection, video_ids = SimpleNamespace(**asked["channel"]), set(asked["video_ids"])
    live = db.query(SocialConnection).filter(
        SocialConnection.user_id == connection.user_id, SocialConnection.platform == PLATFORM,
        or_(SocialConnection.id == connection.id, SocialConnection.platform_user_id == connection.platform_user_id),
        SocialConnection.token_status.is_distinct_from("revoked")).first()
    still = None
    if not asked["links_only"] and (live is None or str(live.id) != connection.id):
        drop_connection_events(db, connection.user_id, connection.id)
    if live is not None:
        video_ids -= _all_video_ids(db, live.id)
        still = {v for v in (live.platform_username, live.platform_display_name, live.platform_avatar_url,
                             live.platform_user_id) if v}
    names = set() if asked["links_only"] else {
        connection.platform_username, connection.platform_display_name, connection.platform_user_id,
        picture_path(connection.platform_avatar_url)}
    clear_call_log(db, connection.user_id, (names | video_ids) - {
        one for value in still or () for one in (value, picture_path(value))})
    return forget(db, connection, video_ids, links_only=asked["links_only"], still=still, repeat=False)


def _found(db: Session, channel: _Channel, scope: dict, table: str, keys: str, column: str, written: str):
    """The rows of ``table`` whose JSON text holds a mark of the channel, in key order."""
    if db.execute(text("SELECT to_regclass(:name)"), {"name": table}).scalar() is None:
        return []  # ADK makes its tables at its first chat
    marks = {f"m{i}": mark for i, mark in enumerate(channel.marks())}
    if not marks:
        return []  # no name or id left to look for (a repeat whose videos the channel holds again)
    held = " OR ".join(f"strpos(body, :{name}) > 0" for name in marks)
    return db.execute(text(
        f"SELECT {keys}, body FROM (SELECT *, {column}::jsonb::text AS body FROM {table} "
        f"WHERE app_name = 'postory' AND user_id = :uid AND {written} < :before OFFSET 0) t WHERE {held} ORDER BY {keys}"
    ), {**scope, **marks}).mappings().all()


def _clear_sessions(db: Session, channel: _Channel, scope: dict) -> int:
    changed = 0
    for row in _found(db, channel, scope, "sessions", "id", "state", "update_time"):
        # Read again under the lock ADK's append takes: a turn may have landed since.
        body = db.execute(text(
            "SELECT state::jsonb::text FROM sessions WHERE app_name = 'postory' AND user_id = :uid AND id = :id "
            "AND update_time < :before FOR UPDATE"), {**scope, "id": row["id"]}).scalar()
        if body is None:
            continue
        held = json.loads(body)
        after = channel.clear(held)
        if after == held:
            continue
        db.execute(text("UPDATE sessions SET state = CAST(:value AS jsonb) "
                        "WHERE app_name = 'postory' AND user_id = :uid AND id = :id"),
                   {"value": json.dumps(after, ensure_ascii=False), "uid": scope["uid"], "id": row["id"]})
        changed += 1
    return changed


def _clear_events(db: Session, channel: _Channel, scope: dict) -> int:
    """A turn's event is written once by ADK and never again: no lock, no marker. A rewritten one
    carries a new revision, so no process shows the messages it parsed from it before
    (``sessions/messages``)."""
    from app.services.sessions.messages import EVENT_REVISION_KEY

    changed = 0
    for row in _found(db, channel, scope, "events", "session_id, id", "event_data", "timestamp"):
        held = json.loads(row["body"])
        after = channel.reply(channel.clear(held))
        if after == held:
            continue
        after["custom_metadata"] = {**(after.get("custom_metadata") or {}), EVENT_REVISION_KEY: uuid4().hex}
        db.execute(text(
            "UPDATE events SET event_data = CAST(:value AS jsonb) "
            "WHERE app_name = 'postory' AND user_id = :uid AND session_id = :session_id AND id = :id"),
            {"value": json.dumps(after, ensure_ascii=False), "uid": scope["uid"],
             "session_id": row["session_id"], "id": row["id"]})
        changed += 1
    return changed
