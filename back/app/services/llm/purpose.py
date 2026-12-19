"""Common call-purpose model tuning for API and optional subscription execution."""
from dataclasses import dataclass
from typing import Literal, Optional

@dataclass(frozen=True)
class PurposeTuning:
    """``effort`` for ``output_config``; ``max_tokens`` overrides the computed cap
    (the caller's output cap plus ``THINKING_HEADROOM[effort]``) once measured."""

    effort: str
    max_tokens: Optional[int] = None
    # The effort on a fallback model (`direct_routes`) when it is not ``effort``: a
    # latency-bound purpose whose budget the fallback misses at ``effort``.
    fallback_effort: Optional[str] = None
    role: Literal["writing", "chat", "fast"] = "chat"


# THE one place the tuned values live, set from the effort sweep (Haiku
# low/medium/high against stored Gemini answers): each purpose at the
# lowest level that held quality. A purpose not listed runs at DEFAULT_TUNING. A
# fixed max_tokens is set where the computed cap left under 1.5x the sweep's
# largest answer.
PURPOSE_EFFORT: dict[str, PurposeTuning] = {
    # Small, latency-bound calls on a live turn. reply_language is medium: at
    # low 3 of 54 answers passed its 8 s budget. On a fallback model (GPT-6 Luna) low:
    # 11-20, 1.6-2.9 s an answer at low against 1.9-9.5 s at medium.
    "reply_language": PurposeTuning("medium", role="fast", fallback_effort="low"),
    "web_search_summary": PurposeTuning("low", role="fast"),
    "link_summary": PurposeTuning("low", role="fast"),
    "post_assistant": PurposeTuning("low", role="fast"),
    # A thread part the planner wrote over its cap, cut to fit.
    "thread_part_shorten": PurposeTuning("low", role="writing"),
    # Studio's read of an account's posting language: one name per post.
    "posting_language": PurposeTuning("low", role="fast"),
    # A live turn's yes/no: does the user ask for the posts in this language.
    "output_language_check": PurposeTuning("low", role="fast"),
    # A link post's claims read against its source, listed where unsupported.
    "post_grounding": PurposeTuning("low"),
    # Connect-time bio.
    "connectors_bio": PurposeTuning("low"),
    "edit_keep_check": PurposeTuning("medium", role="fast"),
    "edit_shape_check": PurposeTuning("medium", role="fast"),
    "post_image_alt": PurposeTuning("medium", role="fast"),
    "chat_photo_read": PurposeTuning("medium", role="fast"),
    "image_prompt_language": PurposeTuning("medium", role="fast"),
    "image_prompt_writer": PurposeTuning("medium", role="fast"),
    "video_prompt_writer": PurposeTuning("medium", role="fast"),
    "video_prompt_refit": PurposeTuning("low", role="fast"),
    "video_skill_router": PurposeTuning("low", role="fast"),
    "settings_generate": PurposeTuning("medium", role="fast"),
    # The hosted edition's public free AI tools: short lists, thinking off.
    "free_ai_tool": PurposeTuning("low", role="fast"),
    "manage_skill_edit": PurposeTuning("medium", role="chat"),
    "manage_element_edit": PurposeTuning("medium", role="chat"),
}
DEFAULT_TUNING = PurposeTuning("medium")


def tuning_for(purpose: str) -> PurposeTuning:
    return PURPOSE_EFFORT.get(purpose, DEFAULT_TUNING)
