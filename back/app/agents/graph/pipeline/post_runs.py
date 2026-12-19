"""One writer run: validate, de-duplicate against the batch, persist.

Split out of ``dispatch.py`` on the 500-line rule. ``dispatch`` decides WHAT to
write (plan, archive, research, briefs) and fans out; everything here is the
per-post loop that turns one brief into one saved post — the retry policy, the
shape/length contract, and the guard that stops three parallel writers handing
the user the same post three times.
"""

import asyncio
import logging
from typing import Any, NamedTuple, Optional

from google.adk.agents.context import Context

from app.agents.graph.pipeline.angles import SEMANTIC_DUPLICATE, cosine, embed_post, is_near_duplicate
from app.agents.graph.pipeline.link_reply import (
    LINK_IN_POST_NOTE,
    link_feedback,
    drop_source_url,
    link_is_eligible,
    links_in_post,
    place_link_reply,
    preserves_link_content,
)
from app.agents.graph.pipeline.fit_facts import CUT_KEY, cut_fact, keep_fit
from app.agents.graph.pipeline.closed_facts import keep_on_post, mark_unsure
from app.agents.graph.pipeline.grounding import (
    Claim, FACTS_ORIGIN, LINK_ORIGIN, check_post, feedback as claims_feedback, link_source,
)
from app.agents.graph.pipeline.carousel import FALLBACK_NOTE, slides_feedback, stage, text_slides, valid_slides
from app.agents.graph.pipeline.lean_length import enforced_limit, keeps_room, saved_texts_over
from app.agents.graph.pipeline.kept_words import changed_words_feedback, kept_words_note, keeps_whole, verbatim_parts
from app.agents.graph.pipeline.network_titles import TITLE_KEY, own_text_title, title_copy
from app.agents.graph.pipeline.post_ideas import duplicate_feedback, is_version_reprint, recreate_feedback
from app.agents.graph.pipeline.schemas import NormalizedPlan, WriterOutput
from app.agents.graph.pipeline.thread_fit import RELAX_AFTER, fit_note, more_parts_feedback
from app.agents.graph.pipeline.thread_saves import cap_overflow, save_parts, save_whole, split_thread
from app.agents.graph.pipeline.turn_notes import MISSING_FACTS_REASON, shortfall_of
from app.agents.graph.pipeline.destination_account import apply_destination_account
from app.agents.graph.pipeline.versions import LINK_PART_KEY, add_network_versions
from app.agents.slug_compat import session_model_slug
from app.agents.graph.pipeline.writers import FAILURE_REASONS, WriterBrief, run_writer_attempt, written_slug
from app.agents.tools.post_language import post_text
from app.agents.tools.post_core import (
    check_char_violation,
    format_char_rejection,
    persist_new_post,
)
from app.agents.tools.post_limits import format_target_rejection, target_ceiling

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 5

# How many extra writer runs one option may spend purely on not duplicating a
# sibling. Bounded because each re-roll is a real LLM call on the user's latency.
MAX_DEDUPE_REROLLS = 1

#: How often a post with closed facts (``closed_facts.py``) goes back to its writer for claims they do not hold.
MAX_FACT_REJECTIONS = 2

#: A run result's count of claims its saved post still makes past its closed facts (``closed_facts.mark_unsure``).
CLAIMS_KEY = "unsure_claims"


class _Draft(NamedTuple):
    """A writer output that passed every check of its own, the claims its source does not hold, and the carousel
    slides it was written with."""

    out: WriterOutput
    claims: list[Claim]
    slides: Optional[list[dict]] = None
    slide_fallback: bool = False


#: What the last attempt may fail on and the post still be saved, its note saying so: a post beats none.
_KEPT_CATEGORIES = ("thread_count", "duplicate", "char_target", "link_in_post", "words_changed", "ungrounded")

DEFAULT_FAILURE = "something went wrong while generating your post."

#: How far under a hard cap a writer that repeated its rejected text word for word is told to aim.
REPEAT_MARGIN = 30


def repeat_feedback(limit: int) -> str:
    """The line for a writer whose over-cap text is its previous rejected one, word for word: the same
    feedback made it echo itself (tries 3-5 one 282-character text under 280)."""
    return (f"\nYour attempt was word for word the same as the previous one. Cut a whole sentence or list "
            f"item, and aim for about {max(limit - REPEAT_MARGIN, limit // 2)} characters.")


def _units(text: str) -> list[str]:
    """``text`` as its whole lines, the last line as its sentences: what a trim drops from the end."""
    import re

    lines = text.rstrip().split("\n")
    sentences = [s for s in re.split(r"(?<=[.!?…])\s+", lines[-1]) if s]
    return [*(line + "\n" for line in lines[:-1]), *(s + " " for s in sentences[:-1]), *sentences[-1:]]


def trimmed_to_fit(norm: NormalizedPlan, out: WriterOutput) -> Optional[WriterOutput]:
    """A single post over its hard cap with whole trailing lines, then sentences, dropped until it fits
    (one left at least), else None: a post beats an error (the owner's call)."""
    units = _units(out.text or "")
    while len(units) > 1:
        units = units[:-1]
        candidate = out.model_copy(update={"text": "".join(units).rstrip(), "parts": None})
        content, _parts = _saved_output(norm, candidate)
        if not check_char_violation(content, norm.char_limit or 0, norm.content_platform):
            return candidate
        if len(units) == 1:
            units = _units(units[0])  # one line left: its sentences next
    return None


def _written_language(norm: NormalizedPlan, out: Optional[WriterOutput]) -> Optional[str]:
    """The language this post is in: the one its brief asked for, else the writer's reading.

    ``norm.languages`` holds one language per writer run (dispatch hands each run
    its own); several mean a batch plan, which names no single run's language.
    """
    asked = norm.languages[0] if len(norm.languages) == 1 else None
    return asked or (out.language if out else None)


def _validate(
    norm: NormalizedPlan, out: WriterOutput, attempt: int, relaxed: bool = False,
) -> tuple[Optional[str], str]:
    """Check a writer output.

    ``relaxed``: a user-fixed part count could not fit the hard per-part cap, so
    the writer may use more parts and the count is no longer checked.

    Returns (rejection_feedback, category) — category is one of
    "" (valid), "empty", "thread_count", "wrong_shape", "link_in_post", "char_limit",
    "char_target", "unwanted_link". The shape is the writer's own; the lengths are the saved parts',
    its link reply placed.
    """
    content, parts = _normalized_output(out)

    if not content:
        return "The post content is empty. Write a meaningful post.", "empty"

    # This hard constraint precedes shape/length checks: a wrong part count can
    # be accepted after retries, but must never mask an unwanted source link.
    if not preserves_link_content(norm) and not link_is_eligible(norm, out):
        links = links_in_post(content, parts)
        if (norm.link_request == "omit" and links) or (norm.source_url and norm.source_url in links):
            return (
                "Remove the unrequested source URL from `text` and `parts` (all URLs when the user "
                "asked for none). Write a standalone post from the ideas, with link_purpose=none "
                "and link_reply=null.",
                "unwanted_link",
            )

    # A missing `parts` list is a WRONG SHAPE, never merely a wrong count — even
    # when the user named an exact part count. The exhaustion branch in
    # run_one_post accepts "thread_count" as a real thread, so categorising a
    # single-post reply that way would persist a non-thread and report success.
    if norm.is_thread and not parts:
        count_hint = (
            f"exactly {norm.thread_parts} entries" if norm.thread_parts is not None else "2+ entries"
        )
        return (
            "A thread was requested but you returned a single post. Put ALL ordered part texts "
            f"in `parts` ({count_hint}). (attempt {attempt}/{MAX_ATTEMPTS})",
            "wrong_shape",
        )
    if norm.is_thread and norm.thread_parts is not None and not relaxed:
        actual = len(parts)
        if actual != norm.thread_parts:
            return (
                f"This thread has {actual} part(s) but the user asked for EXACTLY {norm.thread_parts}. "
                f"Produce a `parts` list of exactly {norm.thread_parts} parts, no more, no less. "
                f"(attempt {attempt}/{MAX_ATTEMPTS})",
                "thread_count",
            )
    # A single post's parts were joined before this check (_one_post_of_parts).

    if norm.link_reply and link_is_eligible(norm, out):
        links = links_in_post(content, parts, x_root=norm.content_platform == "x")
        if links:
            return link_feedback(links, attempt, MAX_ATTEMPTS), "link_in_post"

    content, parts = _saved_output(norm, out)
    limit, limit_desc = enforced_limit(norm)
    if limit is not None:
        for number, part_text in enumerate(parts or [content], 1):
            violation = check_char_violation(part_text, limit, norm.content_platform)
            if violation:
                rejection = format_char_rejection(
                    violation["length"], violation["over_by"], limit, limit_desc, attempt, norm.content_platform,
                    room=keeps_room(limit, norm.char_limit_is_network or norm.char_limit is None),
                )
                if parts:
                    # A thread can carry more: say which part, and that more parts may hold it.
                    rejection = f"Part {number}: {rejection}" + more_parts_feedback(
                        limit, norm.thread_parts, relaxed)
                return rejection, "char_limit"

    if norm.char_target is not None:
        for part_text in (parts or [content]):
            over = check_char_violation(part_text, target_ceiling(norm.char_target), norm.content_platform)
            if over:
                return (
                    format_target_rejection(
                        over["length"], norm.char_target, attempt, norm.content_platform,
                    ),
                    "char_target",
                )

    # A single post too, when the request only adds to the selected post.
    changed = changed_words_feedback(norm, parts or [content])
    if changed:
        return f"{changed} (attempt {attempt}/{MAX_ATTEMPTS})", "words_changed"
    return None, ""


def _one_post_of_parts(norm: NormalizedPlan, out: WriterOutput) -> WriterOutput:
    """A single post that came back as thread parts: the parts joined into one text.

    GPT-6 Luna answered
    a single-post brief with parts five times running; each "set `parts` to null" retry
    took ~20 s and the post failed as "could not produce the requested post structure"
    (the faithful option of "Turn this into 3 posts: <article>" wrote all
    three; briefs.py now tells it it writes one). Joined, the text meets the length check:
    one that fits is the post, one that runs long (several posts glued) gets the length
    feedback, which names what to fix.
    """
    if norm.is_thread:
        return out
    parts = _normalized_output(out)[1]
    if not parts:
        return out
    logger.info(f"[GRAPH:dispatch] a single post came back as {len(parts)} parts: joined into one text")
    return out.model_copy(update={"text": "\n\n".join(p.strip() for p in parts), "parts": None})


def _may_lack_facts(norm: NormalizedPlan) -> bool:
    """Only a post written from a topic can lack its facts; the user's own text or a
    post being rewritten is its own material."""
    return norm.plan.sub_mode == "CREATE" and not (norm.recreate_source_text or norm.revise_source_texts)


# The writer's answer with no text for missing facts, sent back once.
DRAFT_FIRST_FEEDBACK = (
    "You returned no post. Write the post now from what is known, inventing no name, date, number, "
    "feature or result and never saying what you lack, and put your question for the missing facts "
    'in "facts_question".'
)


def _asks_of(norm: NormalizedPlan, out: WriterOutput) -> dict[str, str]:
    """The writer's question for the occurrence's facts, said after its draft:
    only on a post written from a topic, as ``_may_lack_facts``."""
    return {"facts_question": out.facts_question} if out.facts_question and _may_lack_facts(norm) else {}


def _target_overshoot(norm: NormalizedPlan, out: WriterOutput) -> int:
    """How far the longest part of ``out`` runs past the approximate length's ceiling."""
    content, parts = _saved_output(norm, out)
    worst = 0
    for text in (parts or [content]):
        over = check_char_violation(text, target_ceiling(norm.char_target or 0), norm.content_platform)
        worst = max(worst, over["over_by"] if over else 0)
    return worst


def _normalized_output(out: WriterOutput) -> tuple[str, Optional[list[str]]]:
    """(content, thread_parts) normalized exactly like the classic create_post."""
    content = (out.text or "").strip()
    parts: Optional[list[str]] = None
    if out.parts:
        cleaned = [p.rstrip() for p in out.parts if p and p.strip()]
        if len(cleaned) > 1:
            parts = cleaned
            content = cleaned[0]
        elif cleaned:
            content = cleaned[0]
    return content, parts


def _previous_text(out: WriterOutput) -> str:
    """A rejected attempt as its retry brief quotes it: a thread's every part numbered as its rejection
    names them, else its text."""
    parts = _normalized_output(out)[1]
    return ("\n".join(f"[Part {n}] {p}" for n, p in enumerate(parts, 1))[:4000] if parts
            else (out.text or "")[:4000])


def _saved_output(norm: NormalizedPlan, out: WriterOutput) -> tuple[str, Optional[list[str]]]:
    """(content, thread_parts) as the post is saved: the writer's link reply in its place."""
    content, parts = _normalized_output(out)
    return place_link_reply(norm, content, parts, out.link_reply, eligible=link_is_eligible(norm, out))


class BatchGuard:
    """Serializes the "is this option a reprint of a sibling?" check.

    The writers run concurrently and cannot see each other, so the only place a
    collision can be caught is at persist time. Every finished candidate takes
    this lock, compares itself against everything already accepted in the batch,
    and either lands or goes back for one re-roll with the sibling quoted as a
    negative example. Only the check is serialized — the LLM calls stay parallel.

    Two tests, cheapest first: a lexical reprint (free), then cosine distance
    against the accepted siblings, which is the one that actually catches "the
    same post, said differently". Embedding failures degrade to lexical-only.

    ``replaced`` seeds the guard with the posts this turn is throwing away, so a
    recreate is measured against what the user just rejected. That is the case
    the batch check could never see: pressing Recreate on ONE post fans out a
    single writer, which has no sibling to clash with and used to return the same
    idea in different words.
    """

    def __init__(self, semantic: bool = True, replaced: Optional[list[str]] = None,
                 earlier: Optional[list[str]] = None) -> None:
        self._lock = asyncio.Lock()
        self._semantic = semantic
        self.accepted: list[str] = []
        self._vectors: list[list[float]] = []
        # Compared against, never "accepted": these must not be returned to the
        # user as the sibling that won, and they take no vector slot until a
        # candidate needs one (the embedding is lazy, below).
        self._replaced: list[str] = [t for t in (replaced or []) if t and t.strip()]
        self._replaced_vectors: Optional[list[Optional[list[float]]]] = None
        # Earlier versions of the replaced posts (post_ideas.earlier_versions): reprints only, by words.
        # A Recreate keeps its post's point, so all its versions are close in meaning by design.
        # Given (even empty), the turn is a Recreate: its post's versions are held apart more strictly.
        self._earlier: list[str] = [t for t in (earlier or []) if t and t.strip()]
        self._same_version = is_near_duplicate if earlier is None else is_version_reprint

    def is_replaced(self, text: str) -> bool:
        """True when ``text`` is a post this turn replaces (or an earlier version of it), not a sibling."""
        return text in self._replaced or text in self._earlier

    def feedback(self, clash: str) -> str:
        """The rejection text for a candidate that clashed with ``clash`` (:meth:`claim`)."""
        return (recreate_feedback(clash, [*self._replaced, *self._earlier]) if self.is_replaced(clash)
                else duplicate_feedback(clash))

    async def _prior_vectors(self) -> list[Optional[list[float]]]:
        if self._replaced_vectors is None:
            self._replaced_vectors = [await embed_post(t) for t in self._replaced]
        return self._replaced_vectors

    async def claim(self, candidate: str) -> Optional[str]:
        """Accept ``candidate`` (returns None) or return the text it clashes with."""
        # Embed outside the lock: it is a network call, and holding the lock
        # across it would serialize the writers' finishing order for no reason.
        vector = await embed_post(candidate) if self._semantic else None
        prior_vectors: list[Optional[list[float]]] = []
        if self._replaced:
            prior_vectors = await self._prior_vectors() if self._semantic else []
        async with self._lock:
            for i, existing in enumerate(self._replaced):
                if self._same_version(candidate, existing):
                    return existing
                if vector is not None and i < len(prior_vectors):
                    prior = prior_vectors[i]
                    if prior and cosine(vector, prior) >= SEMANTIC_DUPLICATE:
                        return existing
            for existing in self._earlier:
                if self._same_version(candidate, existing):
                    return existing
            for i, existing in enumerate(self.accepted):
                if is_near_duplicate(candidate, existing):
                    return existing
                if vector is not None and i < len(self._vectors):
                    if cosine(vector, self._vectors[i]) >= SEMANTIC_DUPLICATE:
                        return existing
            self.accepted.append(candidate)
            self._vectors.append(vector or [])
            return None


async def run_one_post(
    ctx: Context,
    slug: str,
    base_brief: str,
    norm: NormalizedPlan,
    index: int,
    guard: Optional[BatchGuard] = None,
) -> dict[str, Any]:
    """One post: a FORMAT post is the user's text fixed and formatted by the fast formatter, no
    writer (``format_turn.format_new_post``); the user's own text that needs more
    parts than they allow is split by code, never reworded, and one post of it is saved as
    written (``keeps_whole``), a writer asked only for its title where it carries one; else ``_write_one_post``.
    A saved post lacking words the user asked to keep says so (``kept_words_note``)."""
    from app.agents.graph.format_turn import format_new_post

    formats = getattr(getattr(norm, "plan", None), "sub_mode", "") == "FORMAT"
    verbatim = None if formats else verbatim_parts(norm)
    whole = not formats and verbatim is None and keeps_whole(ctx.state, norm)
    if formats or verbatim is not None or whole:
        # No writer writes it: never stamped with a model the words name.
        slug = session_model_slug(ctx.state) or slug
    if formats:
        result = await format_new_post(ctx, slug, norm, index)
    elif verbatim is not None:
        logger.info(f"[GRAPH:dispatch] post {index}: the user's text kept word for word in {len(verbatim)} parts")
        result = save_parts(ctx, slug, norm, index, verbatim, None, split=False)
    elif whole:
        logger.info(f"[GRAPH:dispatch] post {index}: the user's text kept as written")
        result = {**save_whole(ctx, slug, norm, index), **await own_text_title(ctx, slug, base_brief, index)}
    else:
        result = await _write_one_post(ctx, slug, base_brief, norm, index, guard)
    # What code did to fit it (cut, more parts, split) stays on the post for an AI app's answer.
    keep_fit(ctx.state, result)
    unsure = result.pop(CLAIMS_KEY, 0)
    if result.get("success"):
        keep_on_post(ctx.state, result.get("post_id"), getattr(base_brief, "facts", ""))
        mark_unsure(ctx.state, result.get("post_id"), unsure)
    # A network the user named puts the post on their account there; the
    # chat's other networks get their versions of the saved post (versions.py).
    if result.get("success"):
        apply_destination_account(ctx.state, result.get("post_id"))
    # The writer's title and tags go to the accounts whose posts carry them.
    title = result.pop(TITLE_KEY, None)
    # A format fixes the user's typos by design: no "your words were changed" note for it.
    noted = result if formats else kept_words_note(ctx.state, norm, result)
    return await add_network_versions(ctx, slug, norm, noted, title=title)


def _save(
    ctx: Context, slug: str, norm: NormalizedPlan, index: int, draft: _Draft, relaxed: bool, attempt: int,
) -> dict[str, Any]:
    """Persist a draft that passed every check, and its run's result."""
    out = draft.out
    content, parts = _saved_output(norm, out)
    post = persist_new_post(
        ctx.state, content, parts, written_slug(out, slug),
        requested_char_limit=norm.plan.user_char_limit,
        planned_ordinal=index,
        content_platform=norm.content_platform,
        language=_written_language(norm, out),
        slot=norm.replace_slot,
    )
    logger.info(f"[GRAPH:dispatch] post {index} created (attempt {attempt}): {post['id']}"
                + (" with the writer's facts question" if _asks_of(norm, out) else ""))
    stage(ctx.state, post["id"], norm, out, draft.slides)
    fitted = {}
    if relaxed and parts and len(parts) != norm.thread_parts:
        fitted["fit_note"] = fit_note(norm.thread_parts, len(parts), norm.char_limit, False, norm.keep_wording)
    if draft.slide_fallback:
        fitted["slides_note"] = FALLBACK_NOTE
    link_part = {LINK_PART_KEY: True} if len(parts or []) == 2 and not _normalized_output(out)[1] else {}
    return {"success": True, "post_id": post["id"], **link_part, **fitted, **shortfall_of(out),
            **_asks_of(norm, out), **title_copy(out)}


async def _write_one_post(
    ctx: Context,
    slug: str,
    base_brief: str,
    norm: NormalizedPlan,
    index: int,
    guard: Optional[BatchGuard],
) -> dict[str, Any]:
    """Run one writer with the bounded retry loop; persist on success.

    Mirrors the classic semantics: 5 attempts; char-limit exhaustion fails the
    post; a thread with only a wrong part count after 5 attempts is accepted
    as-is. ``guard`` additionally rejects a result that duplicates a sibling
    option (once — a second collision is persisted rather than failing the post,
    since a near-duplicate beats no post at all).
    """
    feedback = ""
    last_out: Optional[WriterOutput] = None
    last_category = ""
    dedupe_rerolls = 0
    # The attempt closest to the user's approximate length: kept when every one
    # ran long, since a post beats no post.
    closest_target: Optional[WriterOutput] = None
    # A thread under a hard per-part cap can always carry more parts: a
    # user-fixed count is relaxed after RELAX_AFTER over-cap attempts, and the
    # attempt closest to fitting is split to fit when every one still ran over.
    hard_thread = norm.is_thread and norm.char_limit is not None and not norm.char_limit_is_default
    relaxed = False
    char_rejections = 0
    closest_fit: Optional[WriterOutput] = None
    # A single post under a hard cap: the attempt closest to it, trimmed to fit at the end.
    single_hard = (not norm.is_thread and norm.char_limit is not None and not norm.char_limit_is_default
                   and norm.slide_mode != "draw")
    closest_single: Optional[WriterOutput] = None
    last_rejected_text = None
    word_rejections = 0
    # A drawn carousel's slides: one retry, then text slides, nothing drawn.
    deck = norm.slide_mode == "draw"
    slide_rejections = 0
    deck_slides: Optional[list[dict]] = None
    slide_fallback = False
    facts_refused = False
    # A post written from a fetched source is checked against it once (grounding.py). One whose user
    # closed its facts has every draft checked: a rewrite, the duplicate guard's too, is a new text that may
    # invent anew. It goes back twice at most, and the draft with the fewest claims is the one saved.
    facts = getattr(base_brief, "facts", "")
    source = facts or link_source(ctx.state, norm.plan)
    rejections_left = (MAX_FACT_REJECTIONS if facts else 1) if source else 0
    link_checked = False
    fewest: Optional[_Draft] = None
    # The last claims rejection rides along with a later rejection of another kind: a duplicate re-roll of a link
    # post is not checked again, so without it the rewrite brought a rejected claim back.
    claims_note = ""

    async def claims_of(out: WriterOutput) -> list[Claim]:
        return await check_post(source, out, _normalized_output(out)[1], index, FACTS_ORIGIN if facts else LINK_ORIGIN)

    async def unsure(out: WriterOutput) -> dict[str, int]:
        """The result's count for a closed post saved though it failed another check, so never checked above."""
        return {CLAIMS_KEY: len(await claims_of(out))} if facts else {}

    # The brief's kind's fixed guidelines go in the writer's system instruction (writers.WriterBrief).
    rules = getattr(base_brief, "rules", "")
    for attempt in range(1, MAX_ATTEMPTS + 1):
        brief = WriterBrief(base_brief if not feedback else (
            f"{base_brief}\n\n## PREVIOUS ATTEMPT REJECTED\n{feedback}\n"
            "Fix this issue and produce the corrected content."
        ), rules)
        run_id = f"post{index}-try{attempt}"
        try:
            parsed = await run_writer_attempt(ctx, slug, brief, run_id)
        except Exception:
            # Details go to the log/Analytics only — provider error strings
            # (URLs, model IDs, key fragments) must not reach the chat.
            logger.exception(f"[GRAPH:dispatch] writer run failed (post {index}, attempt {attempt})")
            feedback = ""
            # An earlier attempt's post stays kept for the exhaustion path below:
            # a provider error on a later attempt never throws a usable post away.
            if attempt == MAX_ATTEMPTS and last_out is None and closest_target is None and fewest is None:
                return {"success": False, "reason": "the AI model failed to respond."}
            continue

        if parsed is None:
            logger.warning(f"[GRAPH:dispatch] unparseable writer output (post {index}, attempt {attempt})")
            feedback = (
                'Your reply could not be used as a complete post: the JSON may be malformed '
                'or wrapper syntax may have leaked into the post text. Respond ONLY with '
                'a single JSON object without wrapper syntax inside the text: '
                '{"text": "<post text>", "parts": null} (or a parts list for a thread).'
            )
            last_out = None
            last_category = "invalid_json"
            continue

        if parsed.missing_facts and not (parsed.text or "").strip() and _may_lack_facts(norm):
            # A writer that found no fact about the one occurrence and wrote nothing (
            # never a disclaimer saved and charged) is sent back once to draft from what is known,
            # its question after the post (draft first); a second
            # empty answer ends the turn on its question, free.
            if not facts_refused and attempt < MAX_ATTEMPTS:
                facts_refused = True
                logger.info(f"[GRAPH:dispatch] post {index}: writer wrote no post for missing facts — draft first")
                feedback, last_out, last_category = DRAFT_FIRST_FEEDBACK, None, "missing_facts"
                continue
            if fewest is not None:
                break  # its checked draft is a post: never lost to a rewrite that came back empty
            logger.info(f"[GRAPH:dispatch] post {index}: writer found no facts to write from")
            return {"success": False, "missing_facts": True, "reason": MISSING_FACTS_REASON,
                    "facts_question": parsed.facts_question}

        parsed = drop_source_url(norm, _one_post_of_parts(norm, parsed))
        if deck:
            deck_slides = valid_slides(parsed, norm.plan.slides)
            if deck_slides is None:
                slide_rejections += 1
                if slide_rejections < 2 and attempt < MAX_ATTEMPTS:
                    logger.warning(f"[GRAPH:dispatch] post {index} attempt {attempt}: carousel slides rejected")
                    feedback, last_out, last_category = slides_feedback(parsed, norm.plan.slides), parsed, "slides"
                    continue
                # Out of slide retries: the slide copy as text slides when it fits, else the caption.
                deck, slide_fallback = False, True
                logger.warning(f"[GRAPH:dispatch] post {index}: carousel slides fell back to text")
                laid_out = text_slides(parsed)
                if laid_out and not (norm.char_limit and check_char_violation(
                        laid_out, norm.char_limit, norm.content_platform)):
                    parsed = parsed.model_copy(update={"text": laid_out, "parts": None})
        rejection, category = _validate(norm, parsed, attempt, relaxed)
        if rejection is None:
            draft = _Draft(parsed, [], deck_slides if deck else None, slide_fallback)
            if source and (facts or not link_checked):
                # Claims the source does not support go back to the writer, as rejection feedback: its rewrite
                # passes every check above; a link's is not checked again.
                draft = draft._replace(claims=await claims_of(parsed))
                link_checked = True
                if facts and (fewest is None or len(draft.claims) <= len(fewest.claims)):
                    fewest = draft
                if draft.claims and rejections_left and attempt < MAX_ATTEMPTS:
                    rejections_left -= 1
                    claims_note = claims_feedback(draft.claims)
                    feedback = (f"{claims_note}\nYour previous attempt was:\n"
                                f"{_previous_text(parsed)}")
                    last_out, last_category = parsed, "ungrounded"
                    continue
            draft = fewest or draft
            parsed = draft.out
            if guard is not None:
                # The whole post: a thread's later parts came back word-for-word
                # behind a reworded part 1.
                # Its link reply is the same line in every sibling: left out of the test.
                clash = await guard.claim(post_text(*_normalized_output(parsed)))
                # Out of re-rolls (or attempts) we keep the duplicate: a
                # near-identical option still beats handing the user nothing.
                if clash is not None and dedupe_rerolls < MAX_DEDUPE_REROLLS and attempt < MAX_ATTEMPTS:
                    dedupe_rerolls += 1
                    logger.info(
                        f"[GRAPH:dispatch] post {index} duplicates a sibling — re-rolling "
                        f"({dedupe_rerolls}/{MAX_DEDUPE_REROLLS})"
                    )
                    feedback = guard.feedback(clash) + (f"\n\nStill true from before: {claims_note}"
                                                        if claims_note else "")
                    last_out = parsed
                    last_category = "duplicate"
                    continue
            return {**_save(ctx, slug, norm, index, draft, relaxed, attempt),
                    CLAIMS_KEY: len(draft.claims) if facts else 0}

        logger.warning(f"[GRAPH:dispatch] post {index} attempt {attempt} rejected: {rejection[:200]}")
        prev_text = _previous_text(parsed)
        feedback = f"{rejection}\nYour previous attempt was:\n{prev_text}"
        if category == "char_limit" and norm.char_limit and prev_text == last_rejected_text:
            feedback += repeat_feedback(norm.char_limit)
        last_rejected_text = prev_text
        if category == "char_limit" and single_hard and (
                closest_single is None or cap_overflow(norm, parsed) < cap_overflow(norm, closest_single)):
            closest_single = parsed
        last_out = parsed
        last_category = category
        if category == "char_limit" and hard_thread:
            char_rejections += 1
            if closest_fit is None or cap_overflow(norm, parsed) < cap_overflow(norm, closest_fit):
                closest_fit = parsed
            if norm.thread_parts is not None and not relaxed and char_rejections >= RELAX_AFTER:
                relaxed = True
                feedback += more_parts_feedback(norm.char_limit, norm.thread_parts, True)
                logger.info(f"[GRAPH:dispatch] post {index}: part count {norm.thread_parts} relaxed to fit the cap")
        if category == "words_changed":
            # The writer keeps shortening or adding to the user's text: code splits it instead.
            word_rejections += 1
            verbatim = verbatim_parts(norm, fallback=True) if word_rejections >= RELAX_AFTER else None
            if verbatim is not None:
                return save_parts(ctx, slug, norm, index, verbatim, None, split=False)
        if category == "char_target" and (
            closest_target is None
            or _target_overshoot(norm, parsed) < _target_overshoot(norm, closest_target)
        ):
            closest_target = parsed

    # Out of attempts with the user's own text to keep: their words split by code, never
    # an attempt that may have dropped, added or repeated some.
    if hard_thread and norm.keep_wording:
        verbatim = verbatim_parts(norm, fallback=True)
        if verbatim is not None:
            return save_parts(ctx, slug, norm, index, verbatim, None, split=False)

    # A closed post's checked draft passed every other check too: it beats a later attempt that broke one, or none.
    if fewest is not None:
        overlap = {"note": "option overlaps a sibling"} if last_category == "duplicate" else {}
        logger.warning(f"[GRAPH:dispatch] post {index}: out of attempts, its checked draft kept")
        return {**_save(ctx, slug, norm, index, fewest, relaxed, MAX_ATTEMPTS), **overlap,
                CLAIMS_KEY: len(fewest.claims)}

    # Out of attempts. Accept a thread whose only flaw is the part count
    # (classic create_post did the same) or an option that merely echoes a
    # sibling — both are real posts. Anything else reports the failure that
    # actually exhausted the attempts.
    # A char-limit exhaustion against the BUILT-IN ceiling is not a failure the
    # user should pay for with a missing post: nobody asked for that number, and
    # a 540-character research post beats "could not fit post within character
    # limit". A limit the user or their post format actually set still fails hard.
    if (
        last_category == "thread_count" and last_out is not None
        and norm.char_limit is not None and not norm.char_limit_is_default
    ):
        content, parts = _saved_output(norm, last_out)
        if any(check_char_violation(text, norm.char_limit, norm.content_platform)
               for text in (parts or [content])):
            last_category = "char_limit"
    soft_char = last_category == "char_limit" and norm.char_limit_is_default
    # An attempt that only ran past the user's approximate length passed every
    # other check: it beats a later attempt that broke a hard rule, or none.
    if closest_target is not None and last_category not in ("thread_count", "duplicate"):
        last_out, last_category = closest_target, "char_target"
    # What the attempts failed on keeps the post, but never one its network will not deliver.
    if last_category in _KEPT_CATEGORIES and saved_texts_over(norm, last_out):
        last_category = "char_limit"
    # A post whose writer kept its link in the body every time is still a post.
    if last_out is not None and (
        last_category in _KEPT_CATEGORIES
        or soft_char
    ):
        content, parts = _saved_output(norm, last_out)
        post = persist_new_post(
            ctx.state, content, parts, written_slug(last_out, slug),
            requested_char_limit=norm.plan.user_char_limit,
            planned_ordinal=index,
            content_platform=norm.content_platform,
            language=_written_language(norm, last_out),
            slot=norm.replace_slot,
        )
        logger.warning(
            f"[GRAPH:dispatch] post {index}: accepting {last_category} result after {MAX_ATTEMPTS} attempts"
        )
        note = {
            "thread_count": "part count differs from requested",
            "duplicate": "option overlaps a sibling",
            "char_limit": "longer than the default maximum",
            "char_target": "longer than the requested length",
            "link_in_post": LINK_IN_POST_NOTE,
            "words_changed": "",  # said by kept_words_note
            "ungrounded": "",  # its rewrite never came back: the checked post as written
        }[last_category]
        kept_slides = valid_slides(last_out, norm.plan.slides) if deck else None
        stage(ctx.state, post["id"], norm, last_out, kept_slides)
        fallback = {"slides_note": FALLBACK_NOTE} if norm.slide_mode == "draw" and kept_slides is None else {}
        return {"success": True, "post_id": post["id"], "note": note, **fallback, **shortfall_of(last_out),
                **_asks_of(norm, last_out), **title_copy(last_out), **await unsure(last_out)}

    # An attempt that only ran over the cap passed every other check: split, it
    # beats a later attempt that broke something else, or none.
    if hard_thread and (closest_fit is not None or last_category == "char_limit"):
        fitted_post = split_thread(ctx, slug, norm, index, closest_fit or last_out)
        if fitted_post is not None:
            return {**fitted_post, **title_copy(closest_fit or last_out), **await unsure(closest_fit or last_out)}

    # A single post that ran over its hard cap every time: the closest attempt, its whole trailing
    # lines or sentences dropped until it fits, if it then passes every check.
    trimmed = trimmed_to_fit(norm, closest_single) if closest_single is not None else None
    if trimmed is not None and _validate(norm, trimmed, MAX_ATTEMPTS, relaxed)[0] is None:
        content, parts = _saved_output(norm, trimmed)
        post = persist_new_post(
            ctx.state, content, parts, written_slug(trimmed, slug),
            requested_char_limit=norm.plan.user_char_limit,
            planned_ordinal=index,
            content_platform=norm.content_platform,
            language=_written_language(norm, trimmed),
            slot=norm.replace_slot,
        )
        logger.warning(f"[GRAPH:dispatch] post {index}: over the cap {MAX_ATTEMPTS} times, saved trimmed to fit")
        stage(ctx.state, post["id"], norm, trimmed, None)
        return {"success": True, "post_id": post["id"],
                "fit_note": f"One post was cut at the end to fit {norm.char_limit} characters.",
                CUT_KEY: cut_fact(norm.char_limit or 0, norm.content_platform, content,
                                  _saved_output(norm, closest_single)[0]),
                **shortfall_of(trimmed), **_asks_of(norm, trimmed), **title_copy(trimmed), **await unsure(trimmed)}

    # A user-visible dead end that left no trace anywhere — ERROR so product analytics
    # Error Tracking sees it (same reasoning as the edit branch's exhaustion).
    logger.error(
        f"[GRAPH:dispatch] post {index} exhausted {MAX_ATTEMPTS} attempts "
        f"(category={last_category or 'unknown'}, limit={norm.char_limit})",
        extra={
            "session_id": ctx.state.get("_session_id"),
            "user_id": ctx.state.get("_user_id"),
            "failure_kind": f"create_{last_category or 'unknown'}",
        },
    )
    return {"success": False, "reason": FAILURE_REASONS.get(last_category, DEFAULT_FAILURE)}
