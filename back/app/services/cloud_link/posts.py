"""Posts, both ways.

A post whose deliveries are on the cloud's accounts lives on both sides under one id. One that goes out
from an account connected here stays here: the cloud never hears of that account.

Changed on both sides, the later edit stands and the other version is kept beside it as a draft.
"""

from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID, uuid4

from app.models.post import Post
from app.models.sync import SyncAlias
from app.services.sync import documents, journal, writing
from app.services.sync.journal import POST

from . import deliveries, records
from .client import Refused
from .exchange import Exchange, theirs_age

#: The rev of a post the cloud has and this copy has not taken yet: no version is, so it is read first.
NEVER_READ = "-"


# What the cloud may see -----------------------------------------------------------
def for_cloud(x: Exchange, content: dict) -> dict:
    """A post's content as the cloud would hold it: its own ids, and none of the accounts connected here."""
    return {
        **x.outgoing(POST, content),
        "account": None if content["account"] in x.own else content["account"],
        "settings": x.outgoing(POST, {
            **content, "settings": {k: v for k, v in content["settings"].items() if k not in x.own}})["settings"],
    }


def belongs_there(x: Exchange, here: dict) -> bool:
    """Whether the post is the cloud's too: where it goes out from decides, then the user's choice."""
    going = _going(here)
    return bool(going & x.mirrored) or (not going & x.own and bool(x.link.sync_content))


def _going(here: dict) -> set[str]:
    return {d["account"] for d in here["deliveries"] if d["status"] in ("pending", "publishing", "published")}


def _rev(x: Exchange, here: dict) -> str:
    return documents.rev(for_cloud(x, here["content"]))


def _same_words(x: Exchange, one: dict, other: dict) -> bool:
    """Whether two versions say and show the same: losing one of them loses nothing a user wrote. What
    either says of an account connected here alone the other side never holds, so it is no difference."""
    def said(content: dict) -> tuple:
        return (
            [(part["text"], part["delay"], [(f["asset"], f["alt"] or "") for f in part["files"]])
             for part in content["parts"]],
            {key: entry for key, entry in content["settings"].items() if key not in x.own},
            content["comment"] or "", content["comment_delay"], content["plug"],
            content["topic_tag"], content["community_id"],
        )

    return said(one) == said(other)


def _keep_beside(x: Exchange, content: dict) -> None:
    """The version that lost, as a draft of its own. Commits."""
    files = {f["id"]: str(uuid4()) for part in content["parts"] for f in part["files"]}
    parts = [
        {**part, "id": str(uuid4()) if index else None, "files": [{**f, "id": files[f["id"]]} for f in part["files"]]}
        for index, part in enumerate(content["parts"])
    ]
    # Not kept, nothing is overwritten: the failure stops this pass and the post is tried again.
    writing.write_post(
        x.db, x.user, uuid4(), {**content, "parts": parts, "repeat": None, "archived": False}, check=False)


# From the cloud ---------------------------------------------------------------------
def take(x: Exchange, doc: dict) -> None:
    """One post of the cloud as it is now, or its delete."""
    post_id = UUID(doc["id"])
    row, here = x.alias(POST, post_id), x.here(POST, post_id)
    if doc.get("deleted"):
        _take_delete(x, post_id, row, here)
        return
    if here is None:
        gone = x.deleted_here(POST, post_id)
        if row is not None and gone is not None and gone.age < theirs_age(doc):
            # Deleted here after that edit: ``give`` tells the cloud, as of this version.
            row.remote_rev = doc["rev"]
            x.look_again(row)
            return
        if row is None and not x.link.sync_content or not doc["whole"]:
            return
        x.drop(row)
        _write(x, post_id, doc, agreed={})
        return
    if not belongs_there(x, here):
        if row is None and any(d["account"] in x.mirrored for d in doc["deliveries"]):
            # The same post, going out on the cloud's accounts, after the link ended and was made again: its
            # deliveries come back whatever content sync is, or it reads as a draft and could be sent twice.
            _deliveries_alone(x, post_id, doc, None, {})
        return
    agreed = dict(row.deliveries) if row else {}
    if row is not None and row.remote_rev == doc["rev"] or not doc["whole"]:
        _deliveries_alone(x, post_id, doc, row, agreed)
        return
    if row is None or row.local_rev != _rev(x, here):
        mine = journal.change_of(x.db, x.user.id, POST, post_id)
        # Both ages at one moment: a download below would age only theirs.
        later_here = mine is not None and mine.age < theirs_age(doc)
        records.bring_needs(x, doc)
        theirs = _for_here(x, doc["content"])
        differ = not _same_words(x, here["content"], theirs)
        if later_here:
            if differ:
                _keep_beside(x, theirs)
            agreed = deliveries.settle(x, post_id, doc, agreed)
            row = x.pair(POST, post_id, post_id, None, doc["rev"])
            row.deliveries = agreed
            x.look_again(row)
            return
        if differ:
            _keep_beside(x, here["content"])
    _write(x, post_id, doc, agreed, seen=here["rev"])


def _for_here(x: Exchange, content: dict) -> dict:
    return documents.translate(POST, content, x.ids_here(documents.named(POST, content)))


def _write(x: Exchange, post_id: UUID, doc: dict, agreed: dict, *, seen: Optional[str] = None) -> None:
    """Make the post here what it is there. Deliveries here already first: one that ended frees the post
    for writing. ``seen``: the version here this was decided on; edited here meanwhile (a file's download
    takes a while), nothing is written and the post is weighed again. Commits."""
    records.bring_needs(x, doc)
    if seen is not None and ((now := x.here(POST, post_id)) is None or now["rev"] != seen):
        _weigh_again(x, post_id, agreed)
        return
    agreed = deliveries.settle(x, post_id, doc, agreed)
    try:
        writing.write_post(
            x.db, x.user, post_id, _for_here(x, doc["content"]), unseen=x.own, base_rev=seen, check=False)
    except writing.Stale:  # edited between that look and the post's lock
        x.db.rollback()
        _weigh_again(x, post_id, agreed)
        return
    _write_repeat(x, post_id, doc["content"]["repeat"])
    agreed = deliveries.add_missing(x, post_id, doc, agreed)
    deliveries.settle_post(x, post_id, doc)
    _agree(x, post_id, doc, agreed)


def _weigh_again(x: Exchange, post_id: UUID, agreed: dict) -> None:
    row = x.alias(POST, post_id)
    if row is not None:
        row.deliveries = agreed
        x.look_again(row)
    x.db.commit()


def _write_repeat(x: Exchange, post_id: UUID, repeat: Optional[dict]) -> None:
    """The series is the cloud's to run; this copy shows it."""
    post = x.db.get(Post, post_id, populate_existing=True)
    post.repeat_interval = repeat["interval"] if repeat else None
    post.repeat_until = datetime.fromisoformat(repeat["until"]) if repeat and repeat.get("until") else None
    x.db.commit()


def _agree(x: Exchange, post_id: UUID, doc: dict, agreed: dict) -> None:
    here = x.here(POST, post_id)
    row = x.pair(POST, post_id, post_id, _rev(x, here) if here else None, doc["rev"])
    row.deliveries = agreed
    x.db.commit()


def _deliveries_alone(x: Exchange, post_id: UUID, doc: dict, row: Optional[SyncAlias], agreed: dict) -> None:
    agreed = deliveries.settle(x, post_id, doc, agreed)
    agreed = deliveries.add_missing(x, post_id, doc, agreed)
    deliveries.settle_post(x, post_id, doc)
    if row is not None:
        row.deliveries = agreed
    x.db.commit()


def _take_delete(x: Exchange, post_id: UUID, row: Optional[SyncAlias], here: Optional[dict]) -> None:
    if row is None:
        return
    if here is None:
        x.drop(row)
        return
    if not belongs_there(x, here) or row.local_rev != _rev(x, here):  # edited here since: it goes there anew
        row.local_rev = row.remote_rev = None
        x.look_again(row)
        return
    deliveries.settle(x, post_id, {"deliveries": []}, {
        row_id: deliveries.state(x, r) for row_id, r in deliveries.rows(x, post_id).items()})
    writing.delete(x.db, x.user, POST, post_id)
    x.drop(row)


# To the cloud -------------------------------------------------------------------------
def give(x: Exchange, post_id) -> None:
    """Make the cloud hold a post and its deliveries as they are here. Raises :class:`Refused`."""
    post_id = UUID(str(post_id))
    row, here = x.alias(POST, post_id), x.here(POST, post_id)
    if here is None:
        if row is not None and x.deleted_here(POST, post_id):
            # Sync off: a draft deleted here stays there; one that went out through the cloud is taken back.
            if row.remote_id is not None and (x.link.sync_content or row.deliveries):
                answer = _push(x, {"kind": POST, "id": str(post_id), "key": str(post_id), "deleted": True,
                                   "base_rev": row.remote_rev})
                if answer["status"] == "stale" and answer.get("doc"):
                    # Changed there since this side last saw it: the later of the two stands (``take``).
                    take(x, {**answer["doc"], "kind": POST})
                    return
            x.drop(row)
        return
    there = row is not None and row.remote_id is not None
    if not belongs_there(x, here):
        if there and (cancel := deliveries.asks(x, post_id, dict(row.deliveries))["cancel"]):
            # What waits there was taken back here: the cloud hears it, whatever else stays here.
            _cancel_there(x, post_id, row, here, cancel)
            row = x.alias(POST, post_id)
        if row is not None and _going(here) & x.own:
            _retire(x, post_id, row, here)
        return
    agreed = dict(row.deliveries) if there else {}
    asks = deliveries.asks(x, post_id, agreed)
    changed = not there or row.local_rev != _rev(x, here)
    if not changed and not asks["set"] and not asks["cancel"]:
        if row.tries:  # it was refused, and is again what the cloud holds
            x.pair(POST, post_id, post_id, row.local_rev, row.remote_rev)
        return
    if not here["whole"]:
        if _still_uploading(x, post_id):
            raise Refused(409, deliveries.TRANSIENT[0], "A file of this post is still uploading.")
        if asks["set"] or not there:
            raise Refused(422, writing.FILE_MISSING, "A file of this post is not in the media library any more.")
        changed = False
    change = {"kind": POST, "id": str(post_id) if there else None, "key": str(post_id), "deliveries": asks}
    if changed:
        records.send_needs(x, POST, here["content"])
        change.update(
            content=for_cloud(x, here["content"]), base_rev=(row.remote_rev or NEVER_READ) if there else None, unseen=x.unseen)
    change["status"] = here["status"]
    asked = {row_id: deliveries.state(x, r) for row_id, r in deliveries.rows(x, post_id).items()}
    sent_rev = documents.rev(change["content"]) if changed else row.local_rev
    answer = _push(x, change)
    _read_answer(x, post_id, change, answer, agreed, asked, sent_rev)


def _cancel_there(x: Exchange, post_id: UUID, row: SyncAlias, here: dict, cancel: list) -> None:
    agreed = dict(row.deliveries)
    change = {"kind": POST, "id": str(post_id), "key": str(post_id), "deliveries": {"set": [], "cancel": cancel},
              "status": here["status"]}
    asked = {row_id: deliveries.state(x, r) for row_id, r in deliveries.rows(x, post_id).items()}
    answer = _push(x, change)
    # Only the deliveries are agreed: what the post says there was not taken here, so its version is not.
    again = deliveries.refuse(x, post_id, answer.get("deliveries") or {})
    for row_id in cancel:
        if row_id not in again:
            agreed.pop(row_id, None)
            if row_id in asked:
                agreed[row_id] = asked[row_id]
    row = x.alias(POST, post_id)
    if row is not None:
        row.deliveries = agreed
    x.db.commit()


def _push(x: Exchange, change: dict) -> dict:
    x.db.commit()  # no transaction across a call
    answer = x.push(change)
    if answer["status"] == "refused":
        raise Refused(409, answer["error"]["code"], answer["error"]["message"])
    return answer


def _read_answer(x: Exchange, post_id: UUID, change: dict, answer: dict, agreed: dict, asked: dict, rev: str) -> None:
    doc = answer.get("doc")
    if doc is None or answer["status"] == "stale":
        # Changed there since it was read, or deleted there: which version stands is decided as for any change.
        take(x, {**doc, "kind": POST} if doc else {"kind": POST, "id": str(post_id), "deleted": True})
        row = x.alias(POST, post_id)
        if row is not None:
            x.look_again(row)
        return
    refusals = answer.get("deliveries") or {}
    again = deliveries.refuse(x, post_id, refusals)
    for ask in change["deliveries"]["set"]:
        if ask["id"] not in refusals:
            agreed[ask["id"]] = asked[ask["id"]]
    for row_id in change["deliveries"]["cancel"]:
        if row_id not in again:
            agreed.pop(row_id, None)
            if row_id in asked:
                agreed[row_id] = asked[row_id]
    agreed = deliveries.settle(x, post_id, doc, agreed)
    agreed = deliveries.add_missing(x, post_id, doc, agreed)
    deliveries.settle_post(x, post_id, doc)
    row = x.pair(POST, post_id, post_id, rev, doc["rev"])
    row.deliveries = agreed
    x.db.commit()
    if answer.get("repeat"):
        # The cloud does not run this series, so nobody would: it ends here too, and Settings says why.
        _write_repeat(x, post_id, None)
        row.local_rev = _rev(x, x.here(POST, post_id))
        row.error_code, row.error_message = answer["repeat"]["code"][:64], answer["repeat"]["message"][:1000]
        x.db.commit()
    elif again:
        why = refusals[next(iter(again))]
        x.refused(POST, post_id, why["code"], why["message"])


def _still_uploading(x: Exchange, post_id: UUID) -> bool:
    from app.models.post_media import PostMedia

    return x.db.query(PostMedia.id).filter(
        PostMedia.post_id == post_id, PostMedia.status == "pending", PostMedia.unplaced.is_(False),
        PostMedia.created_at > datetime.now(timezone.utc) - timedelta(hours=1),
    ).first() is not None


def _retire(x: Exchange, post_id: UUID, row: SyncAlias, here: dict) -> None:
    """The post goes out from an account connected here now: the cloud's copy of it goes, unless it was
    changed there or something went out from it."""
    sent = any(d["status"] == "published" and d["account"] in x.mirrored for d in here["deliveries"])
    if row.remote_id is not None and not sent:
        # Only as this side last saw it, and only while nothing there waits or went out (``retire``).
        _push(x, {"kind": POST, "id": str(post_id), "key": str(post_id), "deleted": True,
                  "base_rev": row.remote_rev, "retire": True})
    x.drop(row)


def refused(x: Exchange, post_id, no: Refused) -> None:
    """The cloud did not take the post: what waits to go out from it fails here at once. Commits."""
    x.db.rollback()
    if no.code not in deliveries.TRANSIENT:
        row = x.alias(POST, post_id)
        agreed = (row.deliveries if row else None) or {}
        for row_id, delivery in deliveries.rows(x, post_id).items():
            if deliveries.is_live(delivery) and agreed.get(row_id) != deliveries.state(x, delivery):
                deliveries.fail(x, delivery, no.code, no.message)
    x.refused(POST, post_id, no.code, no.message)


__all__ = ["belongs_there", "for_cloud", "give", "refused", "take"]
