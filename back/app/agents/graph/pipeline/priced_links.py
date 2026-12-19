"""One link's read with its price: a page or social link a flat price, a YouTube
video by its length, reserved in the turn's meter (``turn_credits``) before the paid read and
charged only once the read gave text (``context.read_turn_link``)."""

from __future__ import annotations

import logging
from typing import Any

from app.agents.graph.pipeline.kept_sources import source_key
from app.agents.graph.pipeline.source_request import find_url
from app.agents.tools.link_tools import youtube
from app.agents.tools.link_tools.extract import youtube_failed
from app.plans import YOUTUBE_MAX_SECONDS
from app.services import turn_credits
from app.utils.youtube_url import youtube_video_id

logger = logging.getLogger(__name__)

#: The reservation and the act it charges, on a successful result (``{"hold", "charges"}``).
HOLD = "hold"
CHARGES = "charges"


async def read(url: str, state: Any, *, charge: bool = True) -> dict:
    """The extractor's result (``extract_link_content_impl``) for ``url``, or why it was not read: a
    video over the length limit or of unknown length, or the turn's credits (``CREDIT_LIMIT``). ``charge``
    off: Postory's own re-read of a source an older reader stored."""
    # Deferred: context imports this module; the extractor is read off it at call time (one patch point).
    from app.agents.graph.pipeline import context as link_context

    act: dict[str, Any] = {"part": "links"}
    known: dict[str, Any] = {}
    video_id = youtube_video_id(url)
    if video_id:
        try:
            seconds = await youtube.readable_seconds(video_id)
        except youtube.YouTubeReadError as exc:
            return youtube_failed(exc, url)
        act, known = {"part": "youtube", "seconds": seconds}, {"video_seconds": seconds}
    if not charge:
        return await link_context.extract_link_content_impl(url, state, **known)
    # A page read on a local subscription (no Exa there; a video stays Gemini's) costs nothing.
    charges = turn_credits.on_subscription({f"link:{source_key(url)}": act})
    hold = await turn_credits.reserve(charges)
    if isinstance(hold, turn_credits.Shortfall):
        return {"success": False, "reason": turn_credits.CREDIT_LIMIT, "error": turn_credits.refusal_line(hold)}
    try:
        result = await link_context.extract_link_content_impl(url, state, **known)
    except BaseException:
        hold.release()
        raise
    if not (result or {}).get("success"):
        hold.release()
        return result
    if sub := next(iter(charges.values())).get(turn_credits.SUB):
        logger.info("[CREDITS] subscription=%s page_read source=%s credits=0", sub, result.get("source_type"))
    return {**result, HOLD: hold, CHARGES: charges}


def release(result: Any) -> None:
    """Give back what an unused read reserved."""
    hold = result.get(HOLD) if isinstance(result, dict) else None
    if hold is not None:
        hold.release()


def settle(state: Any, result: dict) -> None:
    """Charge the read that gave the turn its text."""
    hold = result.get(HOLD)
    if hold is not None:
        hold.settle(state, result.get(CHARGES) or {})


def source_parts(request: str) -> dict[str, Any]:
    """The most a request's one source can add to its turn (``plans.turn_price``'s parts): its link, a
    YouTube video at the longest length read, else one web search."""
    url = find_url(request)
    if not url:
        return {"web_search": 1}
    return {"youtube": [YOUTUBE_MAX_SECONDS]} if youtube_video_id(url) else {"links": 1}
