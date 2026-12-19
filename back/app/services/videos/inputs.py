"""Video request inputs: motion prompt, skills and reference photo preparation.

Shared by the submit worker and the chat's checked prompt. No job lifecycle writes.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import Session

from app.models.user import User
from app.models.video_generation import VideoGeneration
from app.services.images import references as _references
from app.services.videos.generate import VideoFailure

logger = logging.getLogger(__name__)
#: A start photo alone, no words: the motion the clip gets.
_PHOTO_ONLY_PROMPT = (
    "Bring the photo to life with natural, subtle motion: what would move in this scene moves "
    "gently (hair, leaves, water, steam, light), the camera stays steady with a slight drift. "
    "Keep the scene, colours and composition exactly as in the photo. "
    "No text, captions, logos or watermarks on screen."
)


def motion_prompt(words: str, frames: tuple, post_text: Optional[str] = None, *,
                  skills: tuple = (), references: int = 0, photos: int = 0, audios: int = 0,
                  element_map: tuple = (), continues: bool = False, prompt_max: int = 0,
                  seconds: int = 0, aspect: str = ""):
    """``(prompt sent, writer cost)``: the writer's, else the words as they are with the skills'
    instructions after them (``videos.skills.guidance``). ``photos``: the reference photos it shows (who is who among
    them and the clips: ``element_map``, ``videos.element_refs``); ``audios``: the reference audio it follows;
    ``prompt_max``: the model's own limit (its card), else the shortest any takes; ``seconds`` and ``aspect``: the
    clip's, so an idea is written to fill it."""
    from app.services.videos import prompt_writer

    if words or (post_text and post_text.strip()) or skills or references or photos or audios:
        extra = {"skills": skills, "references": references} if skills or references else {}
        if photos:
            extra["photos"] = photos
        if audios:
            extra["audios"] = audios
        if element_map:
            extra["element_map"] = element_map
        if continues:
            extra["continues"] = True
        if prompt_max:
            extra["prompt_max"] = prompt_max
        if seconds:
            extra["seconds"], extra["aspect"] = seconds, aspect
        written = prompt_writer.write(words, post_text, frames, **extra)
        if written is not None:
            return written.prompt, written.cost_usd
    return plain_prompt(words, skills, element_map), None


def plain_prompt(words: str, skills: tuple = (), element_map: tuple = ()) -> str:
    """The prompt without the writer: the words (a photo alone: :data:`_PHOTO_ONLY_PROMPT`), who is who among the
    references (``videos.element_refs.describe``), then the skills' instructions (``videos.skills.guidance``)."""
    from app.services.videos.element_refs import describe
    from app.services.videos.skills import guidance

    who = describe(element_map)
    refs = (" Reference " + "; ".join(who) + ".") if who else ""
    return ((words or _PHOTO_ONLY_PROMPT) + refs + guidance(skills)).strip()


def skills_now(db: Session, user_id, *, words: str, skills: list, auto: bool) -> tuple[str, list[dict]]:
    """``(the words the writer reads, the skills applied with their instructions)`` a clip asked now gets — the
    ``skills`` named (``videos.skills.requested``' entries), then the router's picks when ``auto`` — as
    :func:`run_submit` picks them. Nothing written; the router's cost is not charged."""
    from app.services.videos import skills as video_skills

    written_words = video_skills.writer_words(db, user_id, words, [s.get("slug") for s in skills])
    applied, _router_cost = _skills_for(db, user_id, None, list(skills), written_words, auto)
    db.rollback()
    return written_words, applied


def prompt_now(db: Session, user_id, *, words: str, frames: tuple, skills: list, auto: bool,
               post_text: Optional[str] = None, references: int = 0, photos: int = 0,
               audios: int = 0, applied: Optional[tuple[str, list[dict]]] = None,
               element_map: tuple = (), continues: bool = False, prompt_max: int = 0) -> tuple[str, list[dict]]:
    """``(the prompt, the skills applied as the row keeps them)`` a clip asked now would be sent with, written
    now as :func:`run_submit` writes it — the skills (:func:`skills_now`, or ``applied``: its answer, already
    read), the writer with who is who among the references (``element_map``): a chat offer card
    shows it before its Generate, which sends it as it is. Nothing is written to the database; the writer's and the
    router's costs are not charged. At most ``prompt_max`` characters: the model's own (its card; Codex:
    a 2,000 cut lost the end of a long Seedance prompt), else ``PROMPT_MAX``."""
    from app.services.videos import skills as video_skills
    from app.services.videos.models import PROMPT_MAX

    written_words, entries = applied or skills_now(db, user_id, words=words, skills=skills, auto=auto)
    prompt, _writer_cost = motion_prompt(written_words, tuple(frames), post_text,
                                         skills=tuple(entries), references=references, photos=photos, audios=audios,
                                         element_map=tuple(element_map), continues=continues,
                                         prompt_max=prompt_max)
    return prompt[:prompt_max or PROMPT_MAX].strip(), [video_skills.stored_entry(s) for s in entries]


def _skills_for(db: Session, user_id, generation_id, stored: list, words: str, auto: bool):
    """``(skills with their instructions, router cost)``: the row's ``stored`` ones still on
    (``videos.skills.load``) and the user's ``always`` general and video skills, then for a clip no agent chose for (``auto``)
    those the pick names from the catalog for ``words``. Nothing is open across the pick's call."""
    from app.services.videos import skills as video_skills

    stored = [*stored, *video_skills.always(db, user_id, skip=[str(e.get("id")) for e in stored or []])]
    entries = video_skills.load(db, user_id, stored)
    cost = None
    room = _max_skills() - len(entries)
    if auto and room > 0:
        user = db.get(User, user_id)
        catalog = video_skills.catalog(db, user, skip=[e["id"] for e in entries]) if user is not None else []
        db.rollback()
        picked = video_skills.pick(words, catalog, room)
        cost = picked.cost_usd
        if picked.slugs:
            ids = {c["slug"]: c["id"] for c in catalog}
            entries += video_skills.load(db, user_id, [{"id": ids[s], "auto": True, "parts": (picked.parts or {}).get(s, [])}
                                                       for s in picked.slugs])
            logger.info("AI video: the router picked %s for %s", picked.slugs, generation_id)
    return entries, cost


def _max_skills() -> int:
    from app.agents.shared.turn_skills import MAX_TURN_SKILLS

    return MAX_TURN_SKILLS


def _frame_bytes(source) -> bytes:
    """A frame photo's bytes from R2 (at most ``MAX_IMAGE_SIZE``)."""
    from botocore.exceptions import ClientError

    from app.services import r2_storage
    from app.services.media import MAX_IMAGE_SIZE

    try:
        data = r2_storage.read_range(source.r2_key, 0, MAX_IMAGE_SIZE + 1)
    except ClientError as exc:
        code = str((exc.response.get("Error") or {}).get("Code") or "")
        raise VideoFailure("reference_unavailable" if code in ("NoSuchKey", "404") else "storage_unavailable") from exc
    except Exception as exc:  # noqa: BLE001 - R2 unconfigured or unreachable
        raise VideoFailure("storage_unavailable") from exc
    if not data or len(data) > MAX_IMAGE_SIZE:
        raise VideoFailure("reference_unavailable")
    return data


def load_frames(db: Session, user_id, refs: list[tuple[str, dict]], aspect: str) -> list[tuple[str, str]]:
    """``(frame_type, data URL)`` for each stored frame, re-read as still the user's live image."""
    from app.services.images.generate import ImageFailure
    from app.services.videos.frames import prepare_frame

    sources = []
    for frame_type, stored in refs:
        try:
            sources.append((frame_type, _references.load(db, user_id, _references.stored([stored]))[0]))
        except ImageFailure as exc:
            raise VideoFailure(exc.code) from None
    db.rollback()  # nothing open across R2
    return [(frame_type, prepare_frame(_frame_bytes(source), aspect)) for frame_type, source in sources]


def last_frame(db: Session, user_id, clip, aspect: str) -> str:
    """The last frame of the user's live clip ``clip`` (``videos.references.VideoRef``) as a start frame's data URL
    cropped to ``aspect``: how a ``frame`` model continues a clip. ``VideoFailure`` ``reference_unavailable``
    when the clip is gone or unreadable, ``storage_unavailable`` without storage."""
    from app.services import r2_storage, video_frames
    from app.services.videos import references as video_refs
    from app.services.videos.frames import prepare_frame

    source = video_refs.sources(db, user_id, [clip])[0]
    db.rollback()  # nothing open across storage
    try:
        url = r2_storage.generate_presigned_get_url(source.r2_key, expires_in=600)
    except Exception as exc:  # noqa: BLE001 - storage unconfigured
        raise VideoFailure("storage_unavailable") from exc
    try:
        frame = video_frames.grab(url, float(source.seconds or clip.seconds or 0))  # its end: the last frame
    except video_frames.FrameRefused as exc:
        raise VideoFailure("reference_unavailable") from exc
    return prepare_frame(frame.data, aspect)


def load_reference_photos(db: Session, user_id, stored: Optional[list]) -> list[str]:
    """Each stored reference photo, re-read as still the user's live image, whole as a data URL (never cropped:
    a logo stays a logo)."""
    from app.services.images.generate import ImageFailure
    from app.services.videos.frames import prepare_reference_photo

    refs = _references.stored([r for r in stored or [] if isinstance(r, dict)])
    if not refs:
        return []
    try:
        sources = _references.load(db, user_id, refs)
    except ImageFailure as exc:
        raise VideoFailure(exc.code) from None
    db.rollback()  # nothing open across R2
    return [prepare_reference_photo(_frame_bytes(source)) for source in sources]


def _post_text(db: Session, row: VideoGeneration, sent: Optional[str]) -> Optional[str]:
    """A post's video: the text of its part (``sent``, the composer's unsaved text, else the
    stored — ``images.prompt_writer.post_text``), for the writer; None for any other target."""
    if row.target != "post" or row.post_id is None:
        return None
    from app.services.images.prompt_writer import post_text

    try:
        text = post_text(db, row.post_id, row.target_segment_id, bool(row.target_unplaced), sent)
    except Exception:  # noqa: BLE001 - the clip is made from the words alone
        logger.error("AI video: post text unread for %s", row.id, exc_info=True,
                     extra={"failure_kind": "ai_video_prompt_writer"})
        db.rollback()
        return None
    return text.part or None


def _sum_costs(*costs: Optional[Decimal]) -> Optional[Decimal]:
    known = [Decimal(c) for c in costs if c is not None]
    return sum(known, Decimal("0")) if known else None
