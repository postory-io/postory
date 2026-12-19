"""One idea per post: the writer picks the shape.

Several posts on one subject each get one distinct idea, WHAT the post says (``PostPlan.angles``, the field's
old name kept: image prompts read it), never a form: the writer picks the shape. It is required and equal to
the count: agent v2's ``validate.check_create`` refuses a create without it, the old planner is asked once more
(``dispatch``, :func:`replan_ideas`); still none, the writers run on the topic with ``BatchGuard`` alone, never
a failed turn. A Recreate gets none (its topic is its post): its task text and the guard, which also reads the
post's earlier versions, move it (:func:`earlier_versions`, :data:`VERSION_OF_KEY`).
"""

from __future__ import annotations

import logging
from typing import Any, Optional, Sequence

from pydantic import Field

from app.agents.graph.pipeline.angles import is_near_duplicate, similarity
from app.agents.graph.pipeline.schemas import NormalizedPlan, PostPlan
from app.agents.tools.post_language import post_text

logger = logging.getLogger(__name__)

#: On a post that replaced another: the first post of that line, so a Recreate knows every earlier version.
VERSION_OF_KEY = "version_of"
#: The most earlier versions a Recreate is held against (the latest).
MAX_EARLIER_VERSIONS = 6
#: Word-trigram overlap that makes a Recreate a reprint of a version of its post (:func:`is_version_reprint`).
VERSION_REPRINT_JACCARD = 0.15


# ---------------------------------------------------------------------------
# The ideas
# ---------------------------------------------------------------------------

def distinct_ideas(ideas: Optional[Sequence[Any]], count: int) -> list[str]:
    """``ideas`` when they are one distinct idea for each of ``count`` posts, else []."""
    cleaned = [" ".join(i.split()) for i in ideas or [] if isinstance(i, str) and i.strip()]
    return cleaned if len(cleaned) == count and len({i.casefold() for i in cleaned}) == count else []


def own_topics(topics: Optional[Sequence[Any]], count: int) -> bool:
    """The posts are on different subjects, one named per post (``briefs._post_topics``)."""
    cleaned = [t.strip() for t in topics or [] if isinstance(t, str) and t.strip()]
    return len(cleaned) == count and len({t.casefold() for t in cleaned}) > 1


def posts_per_language(norm: NormalizedPlan) -> int:
    return max(norm.regeneration_counts) if norm.regeneration_counts else norm.total_posts // max(len(norm.languages), 1)


def is_recreate(state: Any, norm: NormalizedPlan) -> bool:
    """The turn writes posts over again from the posts themselves (or the user's stored original): a claim of
    the planner's moved their topic. A correction or a new subject of posts already written is not."""
    from app.agents.graph.pipeline.regeneration import pasted_source

    plan = norm.plan
    return bool(
        norm.board_recreate or norm.recreate_source_text is not None or norm.details_rewrite_ids
        or norm.combine_source_texts
        or (norm.redo_ids and (plan.closer_to_original
                               or (plan.redo_kind == "new_versions" and not pasted_source(state, plan)))))


def takes_ideas(state: Any, norm: NormalizedPlan) -> bool:
    """This turn's posts each take an idea: several in one language, none a Recreate or the user's own words."""
    return (posts_per_language(norm) > 1 and norm.plan.sub_mode != "FORMAT" and not norm.keep_wording
            and not is_recreate(state, norm))


def needs_ideas(state: Any, norm: NormalizedPlan) -> bool:
    """Several posts on ONE subject and not one idea for each: the planner is asked for them once more."""
    count = posts_per_language(norm)
    return (takes_ideas(state, norm) and not norm.plan.photos_one_each
            and not own_topics(norm.plan.post_topics, count) and not distinct_ideas(norm.plan.angles, count))


def writer_ideas(state: Any, norm: NormalizedPlan) -> list[str]:
    """Each post's idea ("" for none), one per post of a language. A list that does not match the count is
    dropped whole: paired by index, it would hand a post another post's idea."""
    count = posts_per_language(norm)
    ideas = distinct_ideas(norm.plan.angles, count) if takes_ideas(state, norm) else []
    return ideas or [""] * count


def ideas_feedback(count: int) -> str:
    return (f"\n\nYOUR LAST PLAN WRITES {count} POSTS ON ONE SUBJECT WITHOUT AN IDEA FOR EACH. Answer again with the "
            f"same plan and exactly {count} distinct entries in angles (see angles above).")


async def replan_ideas(ctx: Any, state: Any, norm: NormalizedPlan) -> None:
    """The old planner's one more try for the missing ideas, taken into the plan; nothing else of that answer
    is read, so the plan the user's quotes were checked on stays."""
    from app.agents.graph.pipeline.create_place import remember_post_prompts
    from app.agents.graph.pipeline.planner import replan_post_once

    count = posts_per_language(norm)
    logger.info("[GRAPH:dispatch] %d posts on one subject, %d idea(s): asking the planner once more",
                count, len(norm.plan.angles or []))
    again = await replan_post_once(ctx, ideas_feedback(count), "post-plan-ideas")
    ideas = distinct_ideas(again.angles, count) if again else []
    if not ideas:
        logger.info("[GRAPH:dispatch] no ideas: the writers run on the topic and the duplicate guard")
        return
    norm.plan.angles = ideas
    remember_post_prompts(state, norm.plan)


# ---------------------------------------------------------------------------
# What the planner, the agent and the writer are told
# ---------------------------------------------------------------------------

PLAN_FIELD = ("Several posts on one subject: exactly one short, distinct idea per post, WHAT it says, never its "
              "form; see planner instructions.")


# Its name and docstring are what the model gets as the response schema's name and description (ADK reads the
# title): kept as they are, so the planner's input does not move.
class LeanPostPlan(PostPlan):
    """The planner's output schema: ``PostPlan`` with :data:`PLAN_FIELD` (the description is all that differs)."""

    angles: list[str] = Field(default_factory=list, description=PLAN_FIELD)


def idea_section(idea: str, has_format: bool) -> str:
    """The brief's section of a post's idea."""
    return (f"## This post's idea\n{idea}\n"
            "It is what this post says, never its form: the opening, structure and length are yours"
            + (" within the post format in Session config, which wins over the idea" if has_format else "")
            + ". It adds no fact: say it with the facts the task, the source or the research gives, and where they do "
            "not hold part of it, leave that part out.")


def duplicate_feedback(existing: str) -> str:
    """Rejection text for a writer that landed on a sibling's post."""
    return (
        "Another post of this batch already says this. Yours must not overlap with it.\n\n"
        f"Already written (do NOT repeat its point or its opening line):\n- {existing.strip()[:400]}\n\n"
        "Write a genuinely different post on the same topic, on the idea your brief gives if it gives one: "
        "a different point, a different first line."
    )


def recreate_feedback(replaced: str, others: Sequence[str] = ()) -> str:
    """Rejection text for a writer that reprinted the post this turn replaces, or an earlier version of it."""
    rest = "".join(f"\n- {t.strip()[:400]}" for t in others if t.strip() and t != replaced)
    return (
        "Your post reads as a reprint of a version of it the user already has - they pay to get a new one, not the "
        "same text back.\n\n"
        f"That version (do NOT reuse its sentences, opening line or order of ideas):\n- {replaced.strip()[:1200]}\n"
        + (f"\nThe other versions, not to be repeated either:{rest}\n" if rest else "")
        + "\nKeep the topic and the point of the post being recreated, but write every sentence anew: a different "
        "first line, different wording and a different order of ideas. A thread keeps its part count, and every "
        "part is rewritten."
    )


# ---------------------------------------------------------------------------
# A post's earlier versions
# ---------------------------------------------------------------------------

def _line_of(post: dict) -> str:
    return str(post.get(VERSION_OF_KEY) or post.get("id") or "")


def earlier_versions(state: Any, posts: Sequence[dict]) -> list[str]:
    """The texts ``posts`` had before: what each replaced, turn by turn, and its History before an edit, the
    latest :data:`MAX_EARLIER_VERSIONS`, read from the archive; their current texts are not in it."""
    lines, ids = {_line_of(p) for p in posts}, {str(p.get("id")) for p in posts}
    now = {post_text(p.get("post"), p.get("parts")) for p in posts}
    texts = [post_text(a.get("post"), a.get("parts")) for a in state.get("archived_posts") or []
             if isinstance(a, dict) and str(a.get("id")) not in ids
             and (_line_of(a) in lines or str(a.get("original_post_id") or "") in ids | lines)]
    return list(dict.fromkeys(t for t in texts if t.strip() and t not in now))[-MAX_EARLIER_VERSIONS:]


def recreate_guard_texts(state: Any, norm: NormalizedPlan, replaced: list[str],
                         before: dict[str, dict], archived_ids: list[str]) -> tuple[list[str], Optional[list[str]]]:
    """``(the posts a Recreate replaces, their earlier versions)`` for ``BatchGuard``. ``replaced``: the ones
    this turn archived (the button's); a redo by name archives after the writers, so its posts are read here.
    A correction and "closer to my original" go back to an earlier text on purpose: None, no Recreate to hold apart."""
    from app.agents.graph.pipeline.authorization import button_intent
    from app.agents.shared.constants import RECREATE_INTENT

    plan = norm.plan
    if norm.details_rewrite_ids or norm.adds_to_post or plan.closer_to_original or not is_recreate(state, norm):
        return replaced, None
    if plan.redo_kind != "new_versions" and button_intent(state) != RECREATE_INTENT:
        return replaced, None
    posts = [before[pid] for pid in (archived_ids or norm.redo_ids) if pid in before]
    texts = [t for t in (post_text(p.get("post"), p.get("parts")) for p in posts) if t]
    return replaced or texts, earlier_versions(state, posts)


def is_version_reprint(candidate: str, existing: str) -> bool:
    """True when a Recreate's candidate reads as ``existing``, a version of its post. Stricter than siblings of a
    batch (``is_near_duplicate``): live presses that kept the first line's frame and the order of ideas with a
    synonym here and there measured 0.19-0.21, versions written anew up to 0.06."""
    return is_near_duplicate(candidate, existing) or similarity(candidate, existing) >= VERSION_REPRINT_JACCARD


def stamp_versions(state: Any, norm: NormalizedPlan, results: Sequence[dict], before: dict[str, dict],
                   replaced_ids: Sequence[str]) -> None:
    """Each new post that replaced one keeps its line (:data:`VERSION_OF_KEY`): writer i's is replaced post i's,
    every new post's the one replaced. A combine, or a count that pairs with none, starts its own."""
    if norm.combine_source_texts or not replaced_ids or (1 < len(replaced_ids) != len(results)):
        return
    for i, result in enumerate(results):
        key = f"_pending_post:{result.get('post_id')}"
        old = before.get(str(replaced_ids[i if len(replaced_ids) > 1 else 0]))
        if result.get("success") and old and isinstance(state.get(key), dict):
            state[key] = {**state[key], VERSION_OF_KEY: _line_of(old)}
