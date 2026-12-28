"""The chat's photos onto the posts a turn writes or names.

The planners say which photos by their chat numbers — ``PostPlan.photos`` (with
``photos_one_each`` for "a post for each") and ``EditPlan.photos_add`` /
``photos_replace`` (``plan_actions``); a create turn that names none takes this
turn's photos. Code maps the numbers to the chat's live photos (registry minus
deleted, not expired) and copies them through ``services/chat_attachments/attach``
on one worker thread, never across the event loop.

What it writes: the post's ``db_post_id`` when a shadow was made for it (a create
turn's staged ``_pending_post:*``, so a same-turn schedule copies the media onto
the scheduled post — ``save_session_post`` → ``_copy_shadow_media``; an edit
turn's board post) and ``media_rev`` +1, which makes the card re-read its media.
The reply gets a receipt line per post ("Added photo 1 to post 2.") and each
refusal's own line, in English (finalize localizes them).
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, Optional

from app.agents.graph.pipeline import photo_notes
from app.agents.graph.pipeline.media_undo import recorded as undo_recorded
from app.services.chat_attachments import registry

logger = logging.getLogger(__name__)

#: An edit turn's photo lines when it also runs text ops (``edits.py`` adds them).
ATTACH_NOTES_KEY = "_turn_photo_attach_notes"
STORAGE_NOTE = "The photos couldn't be added right now (storage is unavailable). Add them from the post's media row."
NO_PHOTOS_NOTE = ("There is no photo in this chat to add. Attach one with the paperclip and ask again, "
                  "or add it with the media buttons on the post's card.")
FAILED_NOTE = "The photos couldn't be added to the post. Add them from the post's media row."
NO_PART_NOTE = "The post has no part {part} yet, so nothing was added."


def _live_numbers(state: Any) -> dict[int, str]:
    """``{chat number: photo id}`` of the photos (and videos) that still have a file — never an audio: that is only
    ever a video's sound."""
    return {
        int(e["n"]): str(e["id"]) for e in photo_notes.live_entries(state)
        if not registry.expired(e) and registry.kind(e) != registry.AUDIO
    }


def chosen_photos(state: Any, numbers: list[int]) -> tuple[list[tuple[int, str]], list[int]]:
    """``([(number, id)], numbers with no live photo)``, in the order named, deduplicated."""
    live = _live_numbers(state)
    chosen, missing = [], []
    for n in dict.fromkeys(n for n in numbers if isinstance(n, int) and not isinstance(n, bool)):
        (chosen.append((n, live[n])) if n in live else missing.append(n))
    return chosen, missing


#: The photos this message sent that the running agent v2 action may take when it names none (a list; None:
#: all of them, today's graph). Set around one action by ``agent_v2.adapters.turn_photos_for``: a batch's second
#: create never inherits the attachments another create or a YouTube cover took.
TURN_PHOTOS_KEY = "_v2_action_turn_photos"


def this_turn_numbers(state: Any) -> list[int]:
    allowed = state.get(TURN_PHOTOS_KEY) if state is not None else None
    if isinstance(allowed, list):
        return [n for n in allowed if isinstance(n, int)]
    return registry.photo_numbers(state, sent_visual_ids(state))


def sent_visual_ids(state: Any) -> list[str]:
    """The photos and videos this message sent, never its audio (a video's sound): what a post or an
    image takes when the ask names none."""
    known = registry.by_id(state)
    return [i for i in photo_notes.this_turn_ids(state) if registry.kind(known.get(i)) != registry.AUDIO]


def _missing_note(missing: list[int]) -> Optional[str]:
    if not missing:
        return None
    noun = "photo" if len(missing) == 1 else "photos"
    return f"There is no {noun} {registry.numbers_label(missing)} in this chat to add (deleted, expired or never sent)."


def _attach(user_id: str, state: dict, jobs: list[tuple[dict, list[tuple[int, str]]]], replace: bool,
            part: int = 1) -> list:
    """``[(post id, Outcome | None, line | None)]`` on one worker thread; ``part``: the thread part they go on."""
    from fastapi import HTTPException

    from app.agents.tools.post_limits import turn_destination
    from app.database import SessionLocal
    from app.mcp.errors import McpFailure
    from app.models.user import User
    from app.services.chat_attachments.attach import AttachRefused, attach_photos, live_photos, photo_platform
    from app.services.chat_attachments.new_draft import refused_why

    results: list = []
    db = SessionLocal()
    try:
        user = db.get(User, uuid.UUID(str(user_id)))
        if user is None:
            return results
        ids = [pid for _post, photos in jobs for _n, pid in photos]
        rows = live_photos(db, user.id, str(state.get("_session_id") or ""), ids)
        db.commit()
        for post, photos in jobs:
            pairs = [(n, rows[pid]) for n, pid in photos if pid in rows]
            if not pairs:
                continue
            platform = photo_platform(state, post, turn_destination(state))
            try:
                try:
                    outcome = attach_photos(db, user, state, post, pairs, platform=platform, replace=replace,
                                            part=part)
                except AttachRefused as refused:  # a post that went out: a new draft copying it
                    db.rollback()
                    why = refused_why(state, post.get("id"), user.id, refused)
                    if why is None:
                        raise
                    outcome = _onto_copy(db, user, state, post, pairs, platform, why, replace=replace, part=part)
            except HTTPException as exc:  # the post's draft is gone, or it is publishing now
                db.rollback()
                gone = isinstance(exc.detail, dict) and exc.detail.get("code") == "part_out_of_range"
                results.append((post["id"], None, exc.detail if isinstance(exc.detail, str)
                                else NO_PART_NOTE.format(part=part) if gone else FAILED_NOTE))
                continue
            except McpFailure as exc:
                db.rollback()
                results.append((post["id"], None, STORAGE_NOTE if exc.code == "storage_unavailable" else exc.message))
                continue
            except Exception:
                db.rollback()
                logger.exception("[GRAPH] chat photos not attached to post %s", post.get("id"))
                results.append((post["id"], None, FAILED_NOTE))
                continue
            results.append((post["id"], outcome, None))
    finally:
        db.close()
    return results


def _onto_copy(db, user, state: dict, post: dict, pairs: list, platform: str, why: str, *, replace: bool = False,
               part: int = 1):
    """The photos onto a new draft copying ``post`` (``new_draft``, room made for them):
    its ``Outcome`` with ``made``; the copy is gone again when none went on. ``replace``: the
    copy's earlier chat photos come off, as on the post itself."""
    from app.services.chat_attachments import new_draft
    from app.services.chat_attachments.attach import attach_photos, photo_key, platform_label

    keys = {photo_key(photo.id) for _n, photo in pairs}
    board, _target, _swap = new_draft.copy_with_room(db, user, state, post, platform=platform, adding=len(pairs),
                                                     replace_chat=keys if replace else None, photos=[photo for _n, photo in pairs])
    try:
        outcome = attach_photos(db, user, {**state, "posts": [*(state.get("posts") or []), board]}, board, pairs,
                                platform=platform, replace=replace, part=part)
    except BaseException:
        new_draft.discard(db, user, board)
        raise
    if not outcome.added:
        new_draft.discard(db, user, board)
        return outcome
    outcome.made = {"board": board, "source_id": str(post.get("id")), "why": why, "network": platform_label(platform)}
    return outcome


def _with_outcome(post: dict, outcome: Any) -> dict:
    changed = dict(post)
    if outcome.created_shadow:
        changed["db_post_id"] = outcome.post_id
    if outcome.added or outcome.removed:
        changed["media_rev"] = int(post.get("media_rev") or 0) + 1
    return changed


def _media_numbers(numbers: list[int], videos: set[int]) -> str:
    labels = []
    for kind, selected in (("photo", [n for n in numbers if n not in videos]),
                           ("video", [n for n in numbers if n in videos])):
        if selected:
            labels.append(f"{kind}{'s' if len(selected) > 1 else ''} {registry.numbers_label(selected)}")
    return " and ".join(labels)


def receipt_lines(board: list[dict], results: list, part: int = 1) -> list[str]:
    """The reply's lines: what went on which post (``part``: on that thread part), and every refusal."""
    from app.agents.graph.pipeline.blocker_line import _posts_label
    from app.agents.graph.pipeline.turn_headline import board_number

    lines: list[str] = []
    same: dict[str, list[int]] = {}  # {the media: the board posts it went on} (one line a post before)
    for post_id, outcome, _line in results:
        if outcome is not None and outcome.added and not outcome.made and (n := board_number(board, post_id)):
            same.setdefault(_media_numbers(outcome.added, outcome.video_numbers), []).append(n)
    for post_id, outcome, line in results:
        number = board_number(board, post_id)
        where = f"post {number}" if number else "the post"
        where = f"part {part} of {where}" if part > 1 else where
        if outcome is None:
            lines.append(line)
            continue
        if outcome.made:
            from app.services.chat_attachments.new_draft import made_line

            made = outcome.made
            lines.append(made_line(board_number(board, made["source_id"]), board_number(board, made["board"]["id"]),
                                   made["why"], made["network"],
                                   _media_numbers(outcome.added, outcome.video_numbers)))
            lines.extend(outcome.notes)
            copy = board_number(board, made["board"]["id"])
            lines.extend(_refused_lines(outcome, f"post {copy}" if copy else "the post"))
            continue
        if outcome.removed:
            kinds = []
            for kind, label in (("image", "photo"), ("video", "video"), ("audio", "audio file")):
                count = outcome.removed_media.count(kind)
                if count:
                    kinds.append(label if count == 1 else label + "s")
            lines.append(f"Took the earlier {' and '.join(kinds) or 'attachments'} off {where}.")
        if outcome.added:
            labels = _media_numbers(outcome.added, outcome.video_numbers)
            if part == 1 and len(numbers := same.get(labels) or []) > 1:  # one line for the posts that took the same
                where_all = _posts_label(numbers)
                lines.append(f"Added {labels} to {where_all}.")
            else:
                lines.append(f"Added {labels} to {where}.")
        if outcome.already:
            labels = _media_numbers(outcome.already, outcome.video_numbers).capitalize()
            verb = "is" if len(outcome.already) == 1 else "are"
            lines.append(f"{labels} {verb} already on {where}.")
        lines.extend(outcome.notes)
        lines.extend(_refused_lines(outcome, where))
    return [line for line in dict.fromkeys(lines) if line]


def _refused_lines(outcome: Any, where: str) -> list[str]:
    """One line per photo or video the post refused, naming the post and why ("Video 2 was not added to post 2: X
    takes a video alone…"): an ask for several posts says which one kept it out."""
    return [f"{'Video' if number in outcome.video_numbers else 'Photo'} {number} was not added to {where}: {why}"
            for number, why in getattr(outcome, "refused", None) or []]


async def attach_create_photos(state: Any, posts: list[dict], fields: dict) -> tuple[list[dict], list[str]]:
    """A create turn's photos onto its new posts, before placement: ``(posts as now
    staged, the reply's lines)``. The staged ``_pending_post:*`` carry the shadow."""
    from app.agents.graph.pipeline.turn_headline import merged_board

    named = [n for n in fields.get("photos") or [] if isinstance(n, int)]
    # A carousel's turn: only its photo slides, in order — drawn or text
    # slides take none of this turn's photos (they are a drawn deck's references at most).
    only = bool(fields.get("slide_photos_only"))
    # A photo given only as an example of what to make (image_example_photos) is no post's
    # photo, an image drawn or not: "a joke like this" put the user's meme on the post.
    examples = set(fields.get("image_example_photos") or [])
    sent = [n for n in this_turn_numbers(state) if n not in examples]
    chosen, missing = chosen_photos(state, named if only else (named or sent))
    notes = [note for note in (_missing_note(missing),) if note]
    user_id = state.get("_user_id")
    if not chosen or not posts or not user_id:
        return posts, notes
    if fields.get("photos_one_each"):
        jobs = [(post, [photo]) for post, photo in zip(posts, chosen)]
        placed = {n for _post, photos in jobs for n, _id in photos}
        # This turn's sent photos count too: the planner may name only the ones it placed.
        left = sorted(({n for n, _id in chosen} | set(sent)) - placed)
        if left:  # fewer posts than photos: the rest are said, never dropped silently
            noun = "photo" if len(left) == 1 else "photos"
            notes.append(f"I wrote {len(posts)} post{'s' if len(posts) != 1 else ''}, so {noun} "
                         f"{registry.numbers_label(left)} got no post of {'its' if len(left) == 1 else 'their'} own "
                         f"— ask for a post for {'it' if len(left) == 1 else 'them'} too.")
    else:
        jobs = [(post, chosen) for post in posts]
    snapshot = state.to_dict() if hasattr(state, "to_dict") else dict(state)
    results = await asyncio.to_thread(_attach, str(user_id), snapshot, jobs, False)
    mark_put_on_post(state, results)
    outcomes = {post_id: outcome for post_id, outcome, _line in results if outcome is not None}
    staged = []
    for post in posts:
        outcome = outcomes.get(post["id"])
        if outcome is not None:
            post = _with_outcome(post, outcome)
            state[f"_pending_post:{post['id']}"] = post
        staged.append(post)
    logger.info("[GRAPH:create] chat photos: %s", {
        pid: (o.added, o.left_out) for pid, o in outcomes.items()
    })
    return staged, notes + receipt_lines(merged_board(state), results)


def mark_put_on_post(state: Any, results: list) -> None:
    """The photos these attaches added marked on the chat's registry (``registry.PUT_ON_POST``)."""
    numbers = {n for _pid, outcome, _line in results if outcome is not None for n in outcome.added}
    ids = [str(e["id"]) for e in registry.registry(state) if e.get("n") in numbers]
    marked = registry.marked_put_on_post(state, ids) if ids else None
    if marked is not None:
        state[registry.REGISTRY_KEY] = marked


def take_attach_notes(state: Any) -> list[str]:
    """The photo lines an edit turn with text ops owes its reply (read once)."""
    lines = state.get(ATTACH_NOTES_KEY) or []
    state[ATTACH_NOTES_KEY] = None
    return [line for line in lines if isinstance(line, str)]


def _wants_chat_photos(plan: Any) -> bool:
    return any(bool(getattr(plan, name, None)) for name in ("photos_add", "photos_replace", "photo_to_post"))


def wants_photos(plan: Any) -> bool:
    """The edit turn puts media on a post or writes its images' alt: chat photos, a library file
    (``post_library``) or alt text (``post_alt_text``)."""
    from app.agents.graph.pipeline.post_alt_text import wants_alt
    from app.agents.graph.pipeline.post_library import wants_library

    return _wants_chat_photos(plan) or wants_library(plan) or wants_alt(plan)


@undo_recorded  # "undo" takes it back (media_undo)
async def edit_attach_photos(state: Any, plan: Any) -> list[str]:
    """An edit turn's media steps in order — the chat's photos, then library files onto the post,
    then alt text for its images (which sees what the first two put on) — and the reply's lines."""
    from app.agents.graph.pipeline import post_alt_text, post_library

    lines: list[str] = []
    if _wants_chat_photos(plan):
        lines += await _edit_attach_chat_photos(state, plan)
    if post_library.wants_library(plan):
        lines += await post_library.edit_add_library(state, plan)
    if post_alt_text.wants_alt(plan):
        if _wants_chat_photos(plan) or post_library.wants_library(plan):
            from app.agents.graph.pipeline import post_media

            await post_media.load(state)  # the media just put on gets its alt too
        lines += await post_alt_text.edit_write_alt(state, plan)
    return list(dict.fromkeys(line for line in lines if line))


async def _edit_attach_chat_photos(state: Any, plan: Any) -> list[str]:
    """An edit turn's photos onto the post it names, else the selected one (``edit_image.image_target``,
    never the composer's Where: that is for an image drawn);
    the reply's lines. ``photos_replace`` takes the post's earlier chat photos off."""
    from app.agents.graph.pipeline.edit_image import image_target
    from app.agents.graph.pipeline.edit_planner_recovery import position_not_found

    not_found = position_not_found(state, plan)
    if not_found:
        return [not_found]
    posts = [p for p in state.get("posts") or [] if isinstance(p, dict) and p.get("id")]
    if not posts:
        return ["There are no posts in this chat yet — ask me to write one, and the photo goes on it."]
    post = image_target(state, plan, generated=False)
    if post is None:
        return [f"Which post should get the photo? Select it, or tell me its number in the list (1–{len(posts)})."]
    named = [n for n in plan.photos_add or [] if isinstance(n, int)]
    # "Add the photo to post 1", no number, none sent: the newest, named by the receipt.
    newest = photo_notes.newest_number(state) if plan.photo_to_post else None
    # This turn's photos given only as an example of what to make stay off the post.
    examples = set(getattr(plan, "image_example_photos", None) or [])
    sent = [n for n in this_turn_numbers(state) if n not in examples]
    chosen, missing = chosen_photos(state, named or sent or ([newest] if newest else []))
    notes = [note for note in (_missing_note(missing),) if note]
    user_id = state.get("_user_id")
    if not chosen or not user_id:
        if notes:
            return notes
        if not _live_numbers(state):
            return [NO_PHOTOS_NOTE]
        return ["Which photo should go on the post? Tell me its number, or send it."]
    from app.agents.graph.pipeline.post_media import media_part

    snapshot = state.to_dict() if hasattr(state, "to_dict") else dict(state)
    part = media_part(state)  # a chat v2 edit's part; part 1 else
    results = await asyncio.to_thread(_attach, str(user_id), snapshot, [(post, chosen)], bool(plan.photos_replace),
                                      part)
    mark_put_on_post(state, results)
    outcome = next((o for _pid, o, _line in results if o is not None), None)
    if outcome is not None and outcome.made:
        # The post had gone out: the new draft that took the photos joins the board.
        state["posts"] = [*(state.get("posts") or []), outcome.made["board"]]
        posts = [*posts, outcome.made["board"]]
    elif outcome is not None:
        state["posts"] = [_with_outcome(p, outcome) if isinstance(p, dict) and p.get("id") == post["id"] else p
                          for p in state.get("posts") or []]
    from app.agents.graph.pipeline.post_media import no_later_parts_line

    later = no_later_parts_line(state, post, part) if outcome is not None and outcome.added else ""
    return notes + receipt_lines(posts, results, part) + ([later] if later else [])


def wants_removal(plan: Any) -> bool:
    return bool(getattr(plan, "media_remove", None))


def _remove(user_id: str, state: dict, post: dict, media_ids: list[str]) -> Optional[str]:
    """Take ``media_ids`` off the post's card post (one worker thread); a refusal's line, else None."""
    from fastapi import HTTPException

    from app.database import SessionLocal
    from app.models.user import User
    from app.services.chat_attachments.attach import remove_media
    from app.services.sessions.posts import card_post_id

    db = SessionLocal()
    try:
        user = db.get(User, uuid.UUID(str(user_id)))
        post_id = card_post_id(db, user, post) if user is not None else None
        if post_id is None:
            return FAILED_REMOVE
        remove_media(db, user, uuid.UUID(str(post_id)), [uuid.UUID(i) for i in media_ids])
        return None
    except HTTPException as exc:  # mid-publish, or the media is gone already
        db.rollback()
        return exc.detail if isinstance(exc.detail, str) and exc.status_code == 409 else FAILED_REMOVE
    except Exception:
        db.rollback()
        logger.exception("[GRAPH] media not removed from post %s", post.get("id"))
        return FAILED_REMOVE
    finally:
        db.close()


FAILED_REMOVE = "The media couldn't be taken off the post right now. Remove it from the post's media row."


def _last_image_post(state: Any) -> tuple[Optional[dict], list[str]]:
    """The one board post the chat's newest image(s) went on ("delete it" right after) — a turn's, or one drawn
    outside a turn, which the chat shows last too — and those media's ids, else (None, [])."""
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
    from app.services.images.versions import placements

    for entry in reversed(list(state.get(ACTION_CARDS_LOG_KEY) or [])):
        images = [c for c in (entry or {}).get("cards") or [] if isinstance(c, dict) and c.get("kind") == "image"]
        if not images:
            continue
        placed = [p for c in images for p in placements(c)]
        on = {str(p.get("session_post_id")) for p in placed}
        posts = {str(p.get("id")): p for p in state.get("posts") or [] if isinstance(p, dict)}
        post = posts.get(next(iter(on))) if len(on) == 1 else None
        return post, [str(p["media_id"]) for p in placed if post is not None and p.get("media_id")]
    return None, []


@undo_recorded
async def edit_remove_media(state: Any, plan: Any) -> list[str]:
    """An edit turn's ``media_remove``: those media (by their number in "Media on the
    posts") off the post it names, else the selected one (``edit_image.image_target``); the
    reply's lines. The library keeps each image; the post stays."""
    from app.agents.graph.pipeline import post_media
    from app.agents.graph.pipeline.edit_image import image_target
    from app.agents.graph.pipeline.edit_planner_recovery import position_not_found
    from app.agents.graph.pipeline.turn_headline import board_number

    not_found = position_not_found(state, plan)
    if not_found:
        return [not_found]
    post, just_placed = image_target(state, plan, generated=False), []
    if post is None:  # no post named or selected: the one the last image turn put its image on, that image
        post, just_placed = _last_image_post(state)
    posts = [p for p in state.get("posts") or [] if isinstance(p, dict) and p.get("id")]
    if post is None:
        return [f"Which post should the media come off? Select it, or tell me its number (1–{len(posts)})."]
    where = f"post {board_number(posts, post['id']) or ''}".strip()
    if just_placed:
        held = post_media.stashed(state).get(str(post["id"])) or []
        media = [m for m in held if str(m.get("id")) in just_placed]
    else:
        items = [post_media.media_of(state, post["id"], n) for n in plan.media_remove]
        media = [m for m in items if m is not None]
    if not media:
        return [f"{where.capitalize()} has no such media, so nothing was removed."]
    user_id = state.get("_user_id")
    snapshot = state.to_dict() if hasattr(state, "to_dict") else dict(state)
    refused = await asyncio.to_thread(_remove, str(user_id), snapshot, post, [str(m["id"]) for m in media])
    if refused:
        return [refused]
    state["posts"] = [{**p, "media_rev": int(p.get("media_rev") or 0) + 1} if p.get("id") == post["id"] else p
                      for p in posts]
    # A chat photo taken off was on a post: its card reads "No longer on a post" (registry.PUT_ON_POST).
    marked = registry.marked_put_on_post(state, [c for m in media for c in (m.get("chat_ids") or [m.get("chat_id")]) if c])
    if marked is not None:
        state[registry.REGISTRY_KEY] = marked
    kinds = {m.get("type") or "image" for m in media}
    noun = ({"video": "video", "audio": "audio file"}.get(*kinds, "image") if len(kinds) == 1 else "file") \
        + ("s" if len(media) > 1 else "")
    return [f"Took the {noun} off {where}. It's still in your media library."]


__all__ = [
    "ATTACH_NOTES_KEY", "TURN_PHOTOS_KEY", "attach_create_photos", "chosen_photos", "edit_attach_photos", "edit_remove_media",
    "receipt_lines", "take_attach_notes", "wants_photos", "wants_removal",
]
