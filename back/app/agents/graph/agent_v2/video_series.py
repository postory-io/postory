"""The Video Director in every turn of a video chat, with the state of its videos in parts.

The director's rules were a skill the agent loaded only when it chose to (``use_skill``), so a chat making a video
in parts lost them between turns, and nothing said which part was made and what came next ("…").
One agent stays (no video sub-agent: a handoff loses the chat and the posting
tools ); a chat is a video chat once it has a video card or took the
``video-director`` skill, and from then on :func:`video_block` gives the agent the director's body every turn, its
reference parts still by ``use_skill``, and :func:`read_video_series` reads each video in parts its cards name
(``card.video.series``: title, part, of) with each part's state now — offered, being made, made as Video N, failed.
The user's own instructions and skills stand over it, as over the skill. An AI app's turn reads none.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Optional

logger = logging.getLogger(__name__)

SERIES_KEY = "_v2_video_series"


def _cards(state: Any) -> list[dict]:
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY

    return [card for entry in (state.get(ACTION_CARDS_LOG_KEY) or []) if isinstance(entry, dict)
            for card in entry.get("cards") or []
            if isinstance(card, dict) and card.get("kind") in ("video_offer", "video")
            and isinstance(card.get("video"), dict)]


def video_chat(state: Any) -> bool:
    """A chat that makes AI video: a video card in it, or the Video Director taken in an earlier turn."""
    from app.agents.shared.turn_skills import SKILLS_USED_LOG_KEY
    from app.services.video_director import VIDEO_DIRECTOR_SLUG

    if state is None:
        return False
    if _cards(state):
        return True
    return any(isinstance(s, dict) and s.get("slug") == VIDEO_DIRECTOR_SLUG
               for entry in state.get(SKILLS_USED_LOG_KEY) or [] if isinstance(entry, dict)
               for s in entry.get("skills") or [])


def _uuid(value: Any) -> Optional[uuid.UUID]:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def load(user_id: Any, parts: list[dict], numbers: dict[str, Any]) -> list[dict]:
    """``[{title, of, parts: [{part, status, video_n}]}]``: each video in parts, its parts in order with the newest
    generation of each card (blocking: its own DB session). ``parts``: ``{title, part, of, offer_id, generation_id}``."""
    from app.database import SessionLocal
    from app.models.video_generation import VideoGeneration

    offers = [o for o in (_uuid(p.get("offer_id")) for p in parts) if o]
    ids = [g for g in (_uuid(p.get("generation_id")) for p in parts) if g]
    rows: dict[str, VideoGeneration] = {}
    db = SessionLocal()
    try:
        if offers or ids:
            q = db.query(VideoGeneration).filter(VideoGeneration.user_id == _uuid(user_id))
            found = [*(q.filter(VideoGeneration.offer_id.in_(offers)).order_by(VideoGeneration.created_at).all()
                       if offers else []),
                     *(q.filter(VideoGeneration.id.in_(ids)).all() if ids else [])]
            for row in found:  # the newest press of an offer wins
                if row.offer_id is not None:
                    rows[f"offer:{row.offer_id}"] = row
                rows[f"id:{row.id}"] = row
    finally:
        db.close()
    series: dict[str, dict] = {}
    for p in parts:
        row = rows.get(f"id:{p.get('generation_id')}") or rows.get(f"offer:{p.get('offer_id')}")
        status = "offered" if row is None else ("made" if row.status == "succeeded" else
                                                "failed" if row.status == "failed" else "making")
        n = numbers.get(str(row.chat_attachment_id)) if row is not None and row.chat_attachment_id else None
        entry = series.setdefault(p["title"].lower(), {"title": p["title"], "of": p["of"], "parts": {}})
        entry["of"] = max(entry["of"], p["of"])
        entry["parts"][p["part"]] = {"part": p["part"], "status": status, "video_n": n,  # its last card wins
                                     "prompt": p.get("prompt") or ""}
    return [{**s, "parts": [s["parts"][k] for k in sorted(s["parts"])]} for s in series.values()]


async def read_video_series(state: Any) -> Optional[dict]:
    """The turn's :data:`SERIES_KEY`: ``{"series": [...]}`` in a video chat, None otherwise (an AI app's turn, a chat
    with no video, a failed read — the director's body still goes in then)."""
    import asyncio

    from app.agents.graph.pipeline.carousel import mcp_run
    from app.services.chat_attachments import registry

    if state is None or mcp_run(state) or not video_chat(state):
        return None
    parts = []
    for card in _cards(state):
        s = card["video"].get("series")
        if isinstance(s, dict) and s.get("part") and s.get("of"):
            parts.append({"title": str(s.get("title") or ""), "part": int(s["part"]), "of": int(s["of"]),
                          "offer_id": card.get("offer_id"), "prompt": str(card["video"].get("prompt") or ""),
                          "generation_id": (card["video"].get("generation") or {}).get("id")})
    if not parts:
        return {"series": []}
    numbers = {str(e["id"]): e.get("n") for e in registry.registry(state)}
    try:
        return {"series": await asyncio.to_thread(load, state.get("_user_id"), parts, numbers)}
    except Exception:  # noqa: BLE001 — the turn goes on with the director's body alone
        logger.warning("[GRAPH:v2] video series not read", exc_info=True)
        return {"series": []}


_STATUS = {"offered": "its card is offered, not generated yet", "making": "being made",
           "failed": "failed (nothing charged)"}


def _part_line(p: dict) -> str:
    if p["status"] == "made":
        return f"part {p['part']}: made" + (f", Video {p['video_n']}" if p.get("video_n") else "")
    return f"part {p['part']}: {_STATUS[p['status']]}"


def series_lines(series: list[dict]) -> list[str]:
    """Each video in parts on a line, then each part's prompt: what a start, a change or a new take of that part
    copies word for word (a rewritten part broke the lines the parts share; a new take of a
    made part sent "Remake this 15-second clip…" alone)."""
    out = []
    for s in series:
        have = {p["part"] for p in s["parts"]}
        missing = [n for n in range(1, s["of"] + 1) if n not in have]
        parts = [_part_line(p) for p in s["parts"]] + [f"part {n}: not offered yet" for n in missing]
        out.append(f'- "{s["title"] or "Untitled"}", {s["of"]} parts: ' + "; ".join(parts) + ".")
        out += [f"  part {p['part']} as {'offered' if p['status'] == 'offered' else 'sent'}:\n{p['prompt']}"
                for p in s["parts"] if p.get("prompt")]
    return out


def video_block(state: Any) -> str:
    """The director's body and the chat's videos in parts, in a video chat; '' in any other."""
    from app.agents.shared.fence import fence
    from app.services.video_director import INSTRUCTIONS, VIDEO_DIRECTOR_SLUG

    read = state.get(SERIES_KEY) if state is not None else None
    if not isinstance(read, dict) and not video_chat(state):
        return ""
    lines = ["## Video Director (this chat makes AI video)",
             f"The video-director skill's body, here every turn of this chat: use_skill(\"{VIDEO_DIRECTOR_SLUG}\") "
             "only for one of its parts. The user's own instructions and skills stand over it.",
             INSTRUCTIONS]
    series = (read or {}).get("series") if isinstance(read, dict) else None
    if series:
        lines += ["", "Videos in parts in this chat, as they stand now (say the next step from this: the next part "
                  "to make, or a join once every part is made). A part offered and not made is never written again: its "
                  "card's Generate stays live; to start it at once (start_now) or change it, send its prompt below word "
                  "for word, with only what they asked changed, and the same part, of and series; a new take of a "
                  "made part is its prompt below with only what they asked changed, never a short \"remake this\":", fence("video_series", "\n".join(series_lines(series)))]
    return "\n".join(lines) + "\n\n"


__all__ = ["SERIES_KEY", "read_video_series", "series_lines", "video_block", "video_chat"]
