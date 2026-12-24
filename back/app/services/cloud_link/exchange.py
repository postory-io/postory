"""What one exchange works with, and the pairs of ids it keeps (``SyncAlias``)."""

import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable, Iterable, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.media_asset import MediaAsset
from app.models.media_folder import MediaFolder
from app.models.post import Post
from app.models.post_label import PostLabel
from app.models.skill import Skill
from app.models.sync import CloudLink, SyncAlias
from app.models.user import User
from app.services.sync import documents, journal

from . import accounts
from .client import Cloud

#: A refused record is tried again after 30 s, a minute, two… and then every six hours.
FIRST_RETRY, LAST_RETRY = 30, 6 * 3600



def theirs_age(doc: dict) -> float:
    """How long ago the cloud's change was made, as of this moment: a change here is read as old as it
    is now, so the two are compared at the same instant (``sync._pull`` stamps ``read_at``)."""
    return doc["age"] + (time.monotonic() - doc["read_at"] if "read_at" in doc else 0.0)

@dataclass
class Exchange:
    db: Session
    user: User
    link: CloudLink
    cloud: Cloud
    #: The cloud's accounts shown here; the ones connected here; the cloud's ones not shown here.
    mirrored: set[str] = field(default_factory=set)
    own: set[str] = field(default_factory=set)
    unseen: list[str] = field(default_factory=list)
    #: Run before a file is moved and between its parts: a post due now does not wait for a long video.
    before_transfer: Callable[[], None] = lambda: None
    #: ``sync._due_first`` is running; and what it handed over in this run, by post.
    rushing: bool = False
    rushed: dict = field(default_factory=dict)
    #: The cloud's records written from here since the page in hand was read: what it says of them is old.
    given: set[tuple[str, str]] = field(default_factory=set)
    #: This run's start: the copy has been at work since, so what was sent now after it is not late (``deliveries.asks``).
    began: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def push(self, change: dict) -> dict:
        self.given.add((change["kind"], change["id"] or change["key"]))
        answer = self.cloud.push(change)
        if answer.get("doc") and "age" in answer["doc"]:
            answer = {**answer, "doc": {**answer["doc"], "read_at": time.monotonic()}}  # ``theirs_age``
        return answer

    def read_accounts(self) -> None:
        self.mirrored = {str(row_id) for row_id in accounts.mirrors(self.db, self.user.id)}
        self.own = accounts.own_ids(self.db, self.user.id)
        self.unseen = accounts.unseen(self.db, self.user.id, self.link)

    # Pairs --------------------------------------------------------------------
    def alias(self, kind: str, local_id) -> Optional[SyncAlias]:
        return self.db.get(SyncAlias, (self.user.id, kind, UUID(str(local_id))))

    def alias_of(self, kind: str, remote_id) -> Optional[SyncAlias]:
        return self.db.query(SyncAlias).filter(
            SyncAlias.user_id == self.user.id, SyncAlias.kind == kind, SyncAlias.remote_id == UUID(str(remote_id)),
        ).one_or_none()

    def _row(self, kind: str, local_id) -> SyncAlias:
        row = self.alias(kind, local_id)
        if row is None:
            row = SyncAlias(user_id=self.user.id, kind=kind, local_id=UUID(str(local_id)), deliveries={}, tries=0)
            self.db.add(row)
        return row

    def pair(self, kind: str, local_id, remote_id, local_rev: Optional[str], remote_rev: Optional[str]) -> SyncAlias:
        """Both sides now hold the same record. Commits."""
        other = self.alias_of(kind, remote_id)
        if other is not None and other.local_id != UUID(str(local_id)):
            self.db.delete(other)
            self.db.flush()
        row = self._row(kind, local_id)
        row.remote_id, row.local_rev, row.remote_rev = UUID(str(remote_id)), local_rev, remote_rev
        row.error_code = row.error_message = row.retry_at = None
        row.tries = 0
        self.db.commit()
        return row

    def look_again(self, row: SyncAlias, seconds: float = 0) -> None:
        """Both sides of this record are read again. Commits."""
        row.retry_at = datetime.now(timezone.utc) + timedelta(seconds=seconds)
        self.db.commit()

    def refused(self, kind: str, local_id, code: str, message: str, *, remote_id=None) -> None:
        """Remember why a record did not travel, and when to try it again. Commits. ``remote_id``: the
        cloud's record that could not be written here; one with no record here yet waits under that id."""
        row = self._row(kind, local_id)
        if remote_id is not None:
            row.remote_id = UUID(str(remote_id))
        row.error_code, row.error_message = code[:64], message[:1000]
        row.tries = (row.tries or 0) + 1
        self.look_again(row, min(FIRST_RETRY * 2 ** min(row.tries - 1, 12), LAST_RETRY))

    def drop(self, row: Optional[SyncAlias]) -> None:
        if row is not None:
            self.db.delete(row)
        self.db.commit()

    def move_cursor(self, name: str, read: Optional[str], to: Optional[str], *, synced: bool) -> bool:
        """Remember how far ``name`` (``pull_cursor``, ``push_cursor``) was read, unless the user turned content
        sync on or off meanwhile: then everything is read again, and False. Commits."""
        column = getattr(CloudLink, name)
        moved = self.db.query(CloudLink).filter(
            CloudLink.user_id == self.user.id, column.is_not_distinct_from(read), CloudLink.sync_content.is_(synced),
        ).update({column: to}, synchronize_session=False)
        self.db.commit()
        return bool(moved)

    # Records ------------------------------------------------------------------
    def here(self, kind: str, local_id) -> Optional[dict]:
        """The record as this copy holds it now."""
        local_id = UUID(str(local_id))
        self.db.expire_all()
        return documents.load(self.db, self.user.id, kind, [local_id]).get(local_id)

    def deleted_here(self, kind: str, local_id) -> Optional[journal.Change]:
        """The user's own delete of this record; a sweep that freed room is none."""
        change = journal.change_of(self.db, self.user.id, kind, local_id)
        return change if change and change.deleted and not change.swept else None

    def _alive(self, kind: str, ids: Iterable[UUID]) -> set[UUID]:
        """Of a kind's local ids, those still here."""
        model = {journal.LABEL: PostLabel, journal.FOLDER: MediaFolder, journal.MEDIA: MediaAsset,
                 journal.SKILL: Skill, journal.POST: Post}[kind]
        found = self.db.query(model.id).filter(model.id.in_(set(ids)), model.user_id == self.user.id)
        if kind == journal.MEDIA:
            found = found.filter(MediaAsset.deleted_at.is_(None))
        return {row_id for (row_id,) in found}

    def ids_there(self, names: Iterable[tuple[str, str]]) -> dict[tuple[str, str], str]:
        """The cloud's ids of the local records ``names``."""
        return self._ids(names, SyncAlias.local_id, lambda row: (str(row.local_id), str(row.remote_id)))

    def ids_here(self, names: Iterable[tuple[str, str]]) -> dict[tuple[str, str], str]:
        """This copy's ids of the cloud's records ``names``."""
        found = self._ids(names, SyncAlias.remote_id, lambda row: (str(row.remote_id), str(row.local_id)))
        alive = {
            kind: self._alive(kind, [UUID(v) for (k, _), v in found.items() if k == kind]) for kind in journal.KINDS
        }
        return {key: value for key, value in found.items() if UUID(value) in alive[key[0]]}

    def _ids(self, names, column, read) -> dict[tuple[str, str], str]:
        by_kind: dict[str, set[UUID]] = {}
        for kind, value in names:
            by_kind.setdefault(kind, set()).add(UUID(value))
        out = {}
        for kind, ids in by_kind.items():
            for row in self.db.query(SyncAlias).filter(
                SyncAlias.user_id == self.user.id, SyncAlias.kind == kind, column.in_(ids),
                SyncAlias.remote_id.isnot(None),
            ):
                key, value = read(row)
                out[(kind, key)] = value
        return out

    def outgoing(self, kind: str, content: dict) -> dict:
        """A local record's content as the cloud would hold it, as far as the pairs are known."""
        return documents.translate(kind, content, self.ids_there(documents.named(kind, content)))


__all__ = ["Exchange"]
