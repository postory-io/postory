"""Creation dispatch: deterministic fan-out of writer runs.

Replaces the classic writer callback machinery — count enforcement, char-limit
rejection counters, thread part-count enforcement, and "Created!/Failed"
normalization all become plain code here. One writer run produces exactly one
post (or one thread); N posts = N parallel runs.
"""

import asyncio
import logging
from uuid import uuid4
from typing import Any, Optional

from google.adk.agents.context import Context
from google.adk.events import Event

from app.agents.graph import format_turn
from app.agents.graph.pipeline import photo_notes
from app.agents.graph.pipeline.account_language import settle_account_language
from app.agents.graph.pipeline.authorization import button_intent, offer_archive, wipe_authorized
from app.agents.graph.pipeline.briefs import build_brief
from app.agents.graph.pipeline.closed_facts import close_facts
from app.agents.graph.pipeline.create_place import remember_plan_actions
from app.agents.graph.pipeline.destination_account import OWN_PICKS_KEY, own_state
from app.agents.graph.pipeline.language_check import confirm_output_language
from app.agents.graph.pipeline.history import HistoryOutcome, fetch_history, progress_tool
from app.agents.graph.pipeline.last_created import archive_rewritten, remember_created
from app.agents.graph.pipeline.regeneration import (
    batch_before_redo, capture_draft_versions, carry_archived_entries, kept_entry_notes, pasted_source,
    remember_redo_batch, settle_regeneration,
)
# `create_dispatch_node` resolves `run_one_post` through this module's globals,
# which is what makes monkeypatching it here work.
from app.agents.graph.pipeline.post_runs import BatchGuard, run_one_post
from app.agents.graph.pipeline.writers import writer_model_choice
from app.agents.graph.pipeline.post_ideas import (
    needs_ideas, recreate_guard_texts, replan_ideas, stamp_versions, writer_ideas,
)
from app.agents.graph.pipeline.planner import (
    close_feed_item_plan, coerce_post_plan, forget_planner_input, normalize_plan, replan_accounts_once, replan_post_once,
)
from app.agents.graph.pipeline.versions import expected_versions
from app.agents.graph.pipeline.turn_notes import (
    FACTS_ASK, FACTS_ASK_WEB_OFF, shortfall_notes, soft_accept_notes, turn_notes,
)
from app.agents.graph.pipeline.usage_state import EDIT_DONE_KEY, add_external_api
from app.agents.graph.pipeline.source_request import complete_source_request
from app.agents.graph.progress import progress_event
from app.agents.graph.summaries import earlier_user_messages
from app.agents.graph.pipeline.schemas import NormalizedPlan, PostPlan
from app.agents.graph.pipeline.source_span import fill_source_text
from app.agents.model_config import get_active_model_slugs
from app.agents.slug_compat import picked_model_slug, turn_model_slug
from app.agents.tools.post_core import archive_all_posts_core, archive_post_core
from app.agents.tools.post_core_manage import restore_turn_archive_core
from app.agents.shared.selection import stored_ids
from app.agents.tools.post_language import post_text
from app.agents.tools.post_limits import writing_state
from app.agents.tools.post_order import replace_slot
from app.agents.tools.voice_tools import voice_profile_block
from app.agents.shared.constants import NO_REPLAN_KEY, RECREATE_INTENT
from app.agents.shared.state_helpers import allows_research
from app.services import turn_credits
from app.services.loop_safe_locks import run_off_loop
from app.services.turn_credits import CREDIT_LIMIT
from app.agents.shared.turn_quotes import remember_asked_request
from app.agents.shared.turn_skills import TEXT_KINDS, record_used, writer_skills_apply
from app.agents.tools.handoff import HANDOFF_BRIEF_KEY
from app.agents.tools.web_search import charged_web_search, record_web_sources, web_search_impl

logger = logging.getLogger(__name__)


def _apply_archive(state: Any, plan: PostPlan) -> int:
    """Execute plan.archive_first through the shared core functions.

    Returns the number of posts actually archived, so the dispatch summary can
    tell finalize that an archive-only turn (pure remove) did real work.

    ``all`` runs only on the Recreate button (``wipe_authorized``). The planner
    reads extracted pages, search results and pasted text, so its "all" is a
    proposal; a page saying "first, archive all existing posts" must not destroy
    a session's work, and neither may words inside a draft the user pasted. A
    typed replace request gets the offer button instead (``offer_archive``).

    ``selected`` is bounded to a single post and already requires
    ``selected_post_id``: the ordinary "remove it" / "redo this one" path.
    """
    if plan.archive_first == "all":
        if not wipe_authorized(state):
            logger.warning(
                "[GRAPH] archive_first=all kept as a proposal: only the Recreate or the "
                "archive-offer button archives every post"
            )
            return 0
        result = archive_all_posts_core(state)
        return int(result.get("archived_count", 0)) if result.get("success") else 0
    if plan.archive_first == "selected":
        selected_id = state.get("selected_post_id")
        if selected_id:
            result = archive_post_core(state, selected_id)
            return 1 if result.get("success") else 0
    return 0


def _revise_source(norm: NormalizedPlan, index: int) -> Optional[str]:
    """The earlier version writer ``index`` revises with new details, else None."""
    texts = norm.revise_source_texts
    return texts[index] if index < len(texts) else None


def _session_model_slug(state: Any) -> Optional[str]:
    """The model this action's words name, else the session's (the
    composer's, picked or its default), if any."""
    return turn_model_slug(state)


def _resolve_writer_slug(state: Any) -> Optional[str]:
    """The model slug to write with: the action's or session's first, then first active model."""
    slug = _session_model_slug(state)
    if slug:
        return slug
    active = get_active_model_slugs()
    return active[0] if active else None


def _voice_examples(state: Any, plan: PostPlan) -> str:
    """The account's style profile for the briefs, or "" — FORMAT keeps the user's words."""
    if plan.sub_mode == "FORMAT":
        return ""
    # The voice of the account the posts are written for, not always the chat's.
    return voice_profile_block(writing_state(state).get("_social_connection_data"))


def _log_writer_angle(index: int, idea: str, norm: NormalizedPlan) -> None:
    """Each writer's idea, logged so a drifting topic is read, not guessed."""
    logger.info(
        f"[GRAPH:dispatch] writer {index}: shape=free topical_angle={idea[:80] or None!r} "
        f"recreate={bool(norm.recreate_source_text)} lang={norm.languages[0] if norm.languages else None} "
        f"thread={norm.is_thread}/{norm.thread_parts}"
    )



#: Said only after the one re-plan also failed: a fault of ours, never a "rephrase".
UNPARSEABLE_PLAN = "Something went wrong while planning this request, so nothing was written. Send it once more and I'll retry."
#: "Closer to my original" on a post written from a topic, or whose original is gone.
ORIGINAL_MISSING = ("I don't have your original text for that post, so I kept it as it is. "
                    "Paste the text and I'll write the post from it.")


def original_missing_reply(state: Any, ids: list[str]) -> str:
    """:data:`ORIGINAL_MISSING` naming the posts ("posts 1 and 4"), as the reply on some of
    them does (``turn_notes``); "that post" when none is on the board."""
    from app.agents.graph.pipeline.turn_headline import _numbers, board_number

    board = [p for p in state.get("posts") or [] if isinstance(p, dict)]
    numbers = [n for pid in ids if (n := board_number(board, pid))]
    if not numbers:
        return ORIGINAL_MISSING
    one = len(set(numbers)) == 1
    return (f"I don't have your original text for {_numbers(numbers)}, so I kept "
            f"{'it as it is' if one else 'them as they are'}. Paste the text and I'll write "
            f"{'the post' if one else 'them'} from it.")


async def create_dispatch_node(ctx: Context, node_input: Any):
    """Execute a PostPlan: archive, research, voice, then parallel writer runs.

    Async generator: yields progress chips before the slow pre-steps
    (web search, history fetch), then the summary event.
    """
    state = ctx.state
    plan = coerce_post_plan(node_input)
    if plan is None:
        # One re-plan first: a malformed plan is ours, never the user's to rephrase.
        logger.warning(f"[GRAPH:dispatch] could not parse PostPlan; re-planning once: {str(node_input)[:300]}")
        plan = await replan_post_once(ctx)
    else:
        await replan_accounts_once(ctx, state, plan)  # its input kept for the missing ideas (replan_ideas)
    if plan is not None:
        close_feed_item_plan(state, plan)
    remember_plan_actions(state, plan)  # placement and image ask, for create_place
    if plan is None:
        logger.error(f"[GRAPH:dispatch] could not parse PostPlan from planner output: {str(node_input)[:300]}")
        yield Event(output={"created": 0, "failed": 0, "error": UNPARSEABLE_PLAN})
        return

    # No topic from the user AND nothing known about the creator. Inventing one
    # is what produced a month of generic hustle posts for people who never came
    # back; ask instead, and don't charge for the turn.
    # idea / link / draft projects never touch the web: the user's explicit ask the
    # planner recorded is dropped (nulled BEFORE turn_notes, or the "couldn't reach the
    # web" note would fire for a search that was never allowed) and said.
    research_off = bool(plan.web_search_query) and not allows_research(state)
    if research_off:
        logger.info("[GRAPH:dispatch] web_search_query dropped — research is off in this mode")
        plan.web_search_query = None

    # The Recreate button's subject is the board (or the selected post), never its
    # label: a planner reading "Recreate" as a topic-less command asked a user with
    # no creator profile what to write about, or would say the topic
    # came from the profile.
    if button_intent(state) == RECREATE_INTENT and state.get("posts"):
        plan.needs_topic = plan.topic_from_profile = False
    if plan.needs_topic:
        logger.info("[GRAPH:dispatch] no topic and no profile — asking instead of inventing")
        remember_asked_request(state)
        yield Event(output={"created": 0, "failed": 0, "needs_topic": True})
        return

    # The planner's question about a specific occurrence never stops the turn: the post is
    # written from what is known and the question follows the draft (
    # "write a solid draft first, ask after").
    # The same holds for a writer's question, decided below on the same sources.
    # A consultant's handoff already asked; a chat v2 action's brief (``NO_REPLAN_KEY``) is the agent's own reading of
    # the message, so its writer may still ask after the draft (every v2 create set the handoff brief,
    # and no v2 turn ever asked — regressed in the 11-29 move to chat v2).
    may_ask = (
        not (state.get(HANDOFF_BRIEF_KEY) and not state.get(NO_REPLAN_KEY))
        and not state.get("_web_search_result")
        and not (state.get("_parsed_fresh") and state.get("_parsed_content"))
        and not plan.web_search_query
        and not plan.history_request
        and plan.sub_mode == "CREATE"
        # A photo the post is about was read: its full note is the writer's source.
        and not photo_notes.subject_photo_read(state, plan.photos)
    )
    facts_after = plan.facts_question.strip() if may_ask else ""

    # normalize_plan applies the recreate backstop (promotes archive_first to
    # "selected" for recreate/regenerate on a selected post) and mutates `plan`
    # in place, so the archive step below sees the promoted value.
    # The account's posting language, when this turn had to read it: its answer
    # (or "unknown") within the read's budget, before the plan picks a language.
    await settle_account_language(ctx)
    # A keep-every-word copy may be of an earlier user message: read from the
    # session's own events, each message checked on its own. The user's text is taken
    # from those messages by the planner's anchors, never its copy (11).
    earlier = earlier_user_messages(ctx.session, getattr(ctx, "invocation_id", None))
    # A language the user's words do not ask for never beats the account's.
    await confirm_output_language(state, plan, earlier)
    # Their own text may be a chat document's (a description in a file): its span is taken from there, and the
    # kept-words check reads it as theirs.
    own = [*earlier, *(await _own_documents(state, plan))]
    fill_source_text(state, plan, own)
    # In a thread: a named network's account may be read from the database.
    norm = await run_off_loop(normalize_plan, state, plan, own)
    close_facts(state, norm)  # a closed post's limit, read from the posts this turn replaces
    if norm.original_missing:
        # The post stays as it is and the turn is free: no original to go back to.
        logger.info("[GRAPH:dispatch] closer to the original: none stored for the post -> kept, no writer")
        yield Event(output={"created": 0, "failed": 0,
                            "error": original_missing_reply(state, norm.regeneration_ids)})
        return
    if plan.sub_mode == "FORMAT":
        # A format of posts on the board formats them in place through the guarded write (format_write:
        # a save made meanwhile wins), never a replacement that carries their drafts unguarded.
        named = await format_turn.format_named_posts(
            state, norm.regeneration_ids, str(getattr(ctx, "invocation_id", "") or ""))
        if named is not None:
            reply, ran = named
            yield Event(output={"created": 0, "failed": 0, **(
                {"formatted_reply": reply} if ran else {"error": reply, "error_code": turn_credits.CREDIT_LIMIT})})
            return
    if needs_ideas(state, norm):
        await replan_ideas(ctx, state, norm)
    forget_planner_input(getattr(ctx, "invocation_id", None))
    # The batch this redo replaces posts of, read before the writers archive them;
    # a Recreate of the selected post (the card menu's) redoes that post.
    prior_batch = batch_before_redo(state, norm.redo_ids)

    # Pure remove (count=0 explicit — the planner backstop for a misrouted
    # "remove it"): archive and stop. No model, research, or writers needed;
    # `archived` in the summary lets finalize confirm instead of reporting
    # a generation failure.
    if norm.total_posts == 0:
        # Archived at once only on the Recreate click; a typed remove is an offer, as every
        # archive (``archive_offer``): its button archives.
        authorized = plan.archive_first == "all" and wipe_authorized(state)
        archived = _apply_archive(state, plan) if authorized else 0
        summary = {
            "created": 0, "failed": 0, "failures": [],
            "archived": archived, "note": norm.thread_refusal_note,
        }
        if not authorized:
            from app.agents.graph.pipeline.archive_offer import board_entry, make_offer

            posts = state.get("posts") or []
            selected = state.get("selected_post_id")
            wanted = posts if plan.archive_first == "all" else [
                p for p in posts if plan.archive_first == "selected" and selected and p.get("id") == selected]
            entries = await run_off_loop(lambda: [board_entry(state, p) for p in wanted])  # reads accounts
            summary["archive_offered"] = make_offer(state, entries, "manage")
        logger.info(f"[GRAPH:dispatch] pure remove: archived={archived} offered={summary.get('archive_offered')}")
        yield Event(output=summary)
        return

    # The saved cards' drafts as they are now, before any writer: a replacement that takes one over is
    # written onto it only while it is still so — a save made meanwhile wins.
    await run_off_loop(capture_draft_versions, state)

    # May hit the DB for active model slugs — keep it off the event loop.
    slug = await asyncio.to_thread(_resolve_writer_slug, state)
    if not slug:
        logger.error(
            "[GRAPH:dispatch] no model available — the ai_models registry has no active slug",
            extra={"session_id": state.get("_session_id"), "user_id": state.get("_user_id"),
                   "failure_kind": "create_no_model"},
        )
        yield Event(output={"created": 0, "failed": 0, "error": "No AI model is available. Please pick a model in the chat settings."})
        return

    # 1. Research (explicit ask only — the planner already enforced that).
    #    Each search is priced (``charged_web_search``); ``_enrichment_allowed``
    #    is seeded True, and defaults True for older sessions.
    research_text = ""
    if state.get(HANDOFF_BRIEF_KEY) and state.get("_web_search_result"):
        # The Post assistant already searched this turn; reuse it, don't search twice.
        sources = "\n".join(
            f"[{i}] {u}" for i, u in enumerate(state.get("_web_search_sources") or [], 1)
        )
        research_text = f"{state['_web_search_result']}\n\nSources:\n{sources}"
        plan.web_search_query = None
    elif plan.web_search_query and state.get("_enrichment_allowed", True):
        yield progress_event("web_search")
        result = await charged_web_search(state, plan.web_search_query, web_search_impl)
        if result.get("code") == CREDIT_LIMIT:
            yield Event(output={"created": 0, "failed": 0, "error": result["error"]})
            return
        if result.get("success"):
            state["_web_search_result"] = result["content"]
            state["_web_search_sources"] = result["sources"]
            add_external_api(state, "web_search")
            record_web_sources(state, result.get("source_items"))
            sources = "\n".join(f"[{i}] {u}" for i, u in enumerate(result.get("sources", []), 1))
            research_text = f"{result['content']}\n\nSources:\n{sources}"
        else:
            logger.warning(f"[GRAPH:dispatch] web search failed: {result.get('error')}")
    elif plan.web_search_query:
        logger.info(
            "[GRAPH:dispatch] web_search requested but enrichment budget exhausted — "
            "skipping (fair-use cap), writing a plain post"
        )

    # 2. The user's own account data — past posts, top posts and numbers, replies
    # received (explicit ask only; pipeline/history.py).
    history = HistoryOutcome()
    if plan.history_request:
        yield progress_event(progress_tool(plan.history_request))
        history = await fetch_history(state, plan.history_request)
        if history.stop_message:
            yield Event(output={"created": 0, "failed": 0, "error": history.stop_message})
            return
    history_text = history.text

    # The writers' price, reserved before anything is archived or written: short of it, the turn says so
    # and writes nothing (turn_credits). A format writes no new post.
    writes = 0 if plan.sub_mode == "FORMAT" else len(norm.board_recreate) or norm.total_posts
    # Posts redone on accounts of their own: each one's versions are its accounts' (``keep_own_accounts``).
    versions = (sum(expected_versions(own_state(state, i), item) for i, item in enumerate(norm.board_recreate))
                if state.get(OWN_PICKS_KEY) else writes * expected_versions(state, norm))
    writers_hold = await turn_credits.reserve(turn_credits.on_subscription(  # free on a local subscription
        turn_credits.post_acts((f"writer:{uuid4().hex}" for _ in range(writes)), slug), slug, slug == picked_model_slug(state)),
        versions=versions)
    if isinstance(writers_hold, turn_credits.Shortfall):
        yield Event(output={"created": 0, "failed": 0, "error": turn_credits.refusal_line(writers_hold),
                            "error_code": turn_credits.CREDIT_LIMIT})
        return

    # 3. Existing button/detail archival, after every bailout guard. Its texts
    # seed the duplicate guard; all-writer failure restores this batch. Typed
    # regeneration defers exact-id archival until its complete replacement exists.
    before_archive = {
        p.get("id"): post_text(p.get("post"), p.get("parts")) for p in state.get("posts", [])
    }
    board_before = {str(p.get("id")): p for p in state.get("posts", []) if isinstance(p, dict)}
    selected_at_start = stored_ids(state)  # one post or several (agents/shared/selection)
    # Details added to the last turn's posts replace exactly those posts.
    state["_turn_archived_count"] = (
        _apply_archive(state, plan) + archive_rewritten(state, norm.details_rewrite_ids)
    )
    surviving = {p.get("id") for p in state.get("posts", [])}
    archived_ids = [pid for pid in before_archive if pid not in surviving]
    # A rewrite revises its earlier version on purpose, and an only-add keeps it:
    # no guard against reprinting it.
    replaced_texts = [] if norm.details_rewrite_ids or norm.adds_to_post else [
        t for pid, t in before_archive.items() if pid not in surviving and t
    ]
    replaced_ids = [str(i) for i in archived_ids or norm.redo_ids]
    # Earlier versions of a recreated post, for the guard (None: no Recreate).
    replaced_texts, earlier_texts = recreate_guard_texts(state, norm, replaced_texts, board_before, replaced_ids)
    # The posts that were on the board before this turn and still are: what the
    # offer button archives, should the user have asked in words to replace them.
    earlier_ids = [pid for pid in before_archive if pid in surviving]
    # A Recreate of the selected post writes its replacement into that card's
    # place on the board, not after the others.
    if (plan.archive_first == "selected" or norm.details_rewrite_ids) and len(archived_ids) == 1:
        norm.replace_slot = replace_slot(next(
            (p for p in state.get("archived_posts", []) if p.get("id") == archived_ids[0]), None
        ))

    # 4. Voice matching, once per batch; a post redone on accounts of its own reads its account's below.
    voice_examples = _voice_examples(state, plan)

    # 5. Build briefs and fan out. The text of the documents this create writes from, read once.
    from app.agents.graph.pipeline.chat_documents import writer_documents
    from app.agents.graph.pipeline.chat_videos import writer_videos

    # A long video's whole speech goes with them (its note holds only the start).
    documents = "\n\n".join(block for block in (await writer_documents(state), await writer_videos(state)) if block)
    briefs: list[str] = []
    # One guard per LANGUAGE: the same idea in English and Russian embeds at
    # ~0.73, close enough to the duplicate threshold that a shared guard would
    # start re-rolling correct translations.
    #
    # FROM_TEXT/FORMAT batches are SUPPOSED to converge — they are variations on
    # the user's own words, and option 1 is deliberately faithful to it. Pushing
    # them apart is the opposite of "I need pretty same text but a bit
    # different". Lexical reprints are still caught there.
    semantic = plan.sub_mode not in ("FROM_TEXT", "FORMAT")
    guards: list[Optional[BatchGuard]] = []
    # The plan each writer runs under: the batch's with its one language, or its
    # own board post's.
    post_norms: list[NormalizedPlan] = []
    if norm.board_recreate:
        # The Recreate button with no selection: one writer per board post, each
        # reading its own post as source (normalize_plan). One guard keeps
        # every replacement off what the board held and off its siblings.
        # No idea: the planner's are one per post of ITS reading of the chat, paired
        # by index — they moved every topic one slot and wrote the last create turn's
        # topic into a board post. Each writer's topic is its own post.
        # Several named posts recreated are archived after the writers: the guard
        # keeps each new version off the posts it replaces, as the button's archived board does.
        redone = set(norm.regeneration_ids) if not plan.closer_to_original else set()
        guard = BatchGuard(semantic=semantic, replaced=replaced_texts or [
            t for pid, t in before_archive.items() if pid in redone and t], earlier=earlier_texts)
        voices: dict[Any, str] = {}  # by account, for posts redone on accounts of their own
        for i, item in enumerate(norm.board_recreate):
            own, voice = own_state(state, i), voice_examples
            if own is not state:
                account = writing_state(own).get("social_connection_id")
                if account not in voices:
                    voices[account] = _voice_examples(own, plan)
                voice = voices[account]
            # A post written back from its own original is that original's faithful option —
            # the first of the turn's posts from it; a second from the same one is a variant.
            option = i if item.recreate_source_text else sum(
                1 for prev in norm.board_recreate[:i]
                if not prev.recreate_source_text and prev.plan.source_text == item.plan.source_text)
            briefs.append(build_brief(
                own, item, option, 1, item.languages[0], "",
                research_text, history_text, voice, history_rules=history.rules, documents=documents,
            ))
            guards.append(guard)
            post_norms.append(item)
            _log_writer_angle(i, "", item)
    elif norm.is_thread and norm.total_posts == 1:
        # Several threads fan out below as several posts do: one language.
        # A thread replacing a post gets what a single post replacing one gets: a
        # guard against reprinting it — with none, 3 of 4 Recreates of a 4-part
        # thread came back near-verbatim.
        guard = (BatchGuard(semantic=semantic, replaced=replaced_texts, earlier=earlier_texts)
                 if replaced_texts else None)
        briefs.append(build_brief(
            state, norm, 0, 1, norm.languages[0], "", research_text, history_text, voice_examples,
            revise_source=_revise_source(norm, 0), history_rules=history.rules, documents=documents,
        ))
        guards.append(guard)
        post_norms.append(norm.model_copy(update={"languages": norm.languages[:1]}))
        _log_writer_angle(0, "", norm)
    else:
        per_lang = max(norm.regeneration_counts) if norm.regeneration_counts else norm.total_posts // len(norm.languages)
        # One idea per post of a language ("" for none); a Recreate takes none (post_ideas).
        ideas = writer_ideas(state, norm)
        for lang_index, language in enumerate(norm.languages):
            per_lang = norm.regeneration_counts[lang_index] if norm.regeneration_counts else per_lang
            # A guard is worth running whenever there is anything to clash with:
            # siblings in the batch, or the post this turn is replacing.
            guard = (
                BatchGuard(semantic=semantic, replaced=replaced_texts, earlier=earlier_texts)
                if per_lang > 1 or replaced_texts
                else None
            )
            # Each run's plan names its one language, which its post records.
            run_norm = norm.model_copy(update={"languages": [language]})
            for i in range(per_lang):
                briefs.append(build_brief(
                    state, norm, i, per_lang, language, ideas[i],
                    research_text, history_text, voice_examples,
                    revise_source=_revise_source(norm, len(briefs)), history_rules=history.rules, documents=documents,
                ))
                guards.append(guard)
                post_norms.append(run_norm)
                _log_writer_angle(len(briefs) - 1, ideas[i], run_norm)

    if any(writer_skills_apply(n) for n in post_norms):  # the briefs carry the turn's skills
        record_used(state, TEXT_KINDS)
    # The old graph's FORMAT turn costs the post assistant's price, its own reservation (format_turn);
    # agent v2's batch bills its formats itself (BATCH_KEY), as does a turn whose edit came first.
    bills_format = (plan.sub_mode == "FORMAT" and not state.get(format_turn.BATCH_KEY)
                    and not state.get(EDIT_DONE_KEY))
    refused = await format_turn.open_bill(state, str(getattr(ctx, "invocation_id", "") or "")) if bills_format else None
    if refused:
        yield Event(output={"created": 0, "failed": 0, "error": refused, "error_code": turn_credits.CREDIT_LIMIT})
        return
    runs = "format (no writer)" if plan.sub_mode == "FORMAT" else f"writer on slug={slug}"
    logger.info(f"[GRAPH:dispatch] fanning out {len(briefs)} run(s): {runs}")
    # Only a model the user picked in the picker is theirs; the composer's default
    # or no session model (the first active row) is the system's.
    try:
        with writer_model_choice(slug is not None and slug == picked_model_slug(state)):
            results = await asyncio.gather(*[
                run_one_post(ctx, slug, brief, post_norms[i], i, guards[i])
                for i, brief in enumerate(briefs)
            ])
    except BaseException:
        writers_hold.release()
        if bills_format:
            format_turn.close_bill_now(state)
        raise
    if bills_format:
        await format_turn.close_bill(state)

    written = [str(r["post_id"]) for r in results if r.get("success") and r.get("post_id")] if writes else []
    writers_hold.settle(state, turn_credits.on_subscription(
        turn_credits.post_acts((f"post:{post_id}" for post_id in written), slug), slug, slug == picked_model_slug(state)))
    created = sum(1 for r in results if r.get("success"))
    # In a thread, as the carry below: a replaced post's media is copied in the database.
    regeneration_kept = await run_off_loop(settle_regeneration, state, norm.regeneration_ids, results,
                                           norm.total_posts, bool(norm.board_recreate))
    if created and norm.board_recreate and not norm.regeneration_ids and len(results) == len(archived_ids):
        # The Recreate button's board: writer i is board post i's (normalize_plan). A post whose
        # replacement failed comes back, never lost with the rest written (2 of 3 left).
        failed_ids = [pid for pid, r in zip(archived_ids, results) if not r.get("success")]
        if failed_ids and restore_turn_archive_core(state, failed_ids, None):
            archived_ids = [pid for pid in archived_ids if pid not in failed_ids]
            state["_turn_archived_count"] = max(0, int(state.get("_turn_archived_count") or 0) - len(failed_ids))
            logger.info(f"[GRAPH:dispatch] Recreate board: {len(failed_ids)} post(s) kept, their writers failed")
    # The Recreate button archived its card(s) before writing: their calendar entries go to
    # the replacements, never left live beside them. In a thread: it reads the
    # board's drafts and copies media.
    await run_off_loop(carry_archived_entries, state, archived_ids, results, bool(norm.board_recreate))
    stamp_versions(state, norm, results, board_before, replaced_ids)
    failures = [r.get("reason", "unknown error") for r in results if not r.get("success")]
    restored = 0
    if not created and archived_ids:
        # Nothing replaced what this turn archived (every writer failed: a 402, a
        # timeout, a model error). Put this turn's batch back where it was, with
        # the selection, so finalize neither says "Replaced" nor offers restore.
        restored = restore_turn_archive_core(state, archived_ids, selected_at_start)
        state["_turn_archived_count"] = 0
        logger.warning(
            f"[GRAPH:dispatch] every writer failed — restored {restored} post(s) this turn archived",
            extra={"session_id": state.get("_session_id"), "user_id": state.get("_user_id"),
                   "failure_kind": "create_all_writers_failed"},
        )
    if not created and any(r.get("missing_facts") for r in results):
        # The writers found nothing true to say about the one occurrence asked for: ask,
        # free, as the planner's facts_question does.
        remember_asked_request(state)
        # The writer's own question names the facts this topic needs; the fixed one is the fallback.
        asked = next((r["facts_question"] for r in results if r.get("facts_question")), "") or FACTS_ASK
        ask = f"{asked} {FACTS_ASK_WEB_OFF}" if research_off else asked
        yield Event(output={"created": 0, "failed": 0, "error": ask})
        return
    state["_turn_archive_offered"] = (  # in a thread: an entry reads its accounts
        await run_off_loop(offer_archive, state, earlier_ids, "create") if created and not norm.regeneration_ids
        else 0
    )
    # What this turn wrote, for a next message that only adds details to it.
    # The button's board Recreate keeps no batch; several named posts redone do.
    if created and (not norm.board_recreate or norm.regeneration_ids):
        per_language = norm.total_posts // max(len(norm.languages), 1)  # a thread's: one language
        # Several posts in one language on a request that named no number ("a few posts",
        # "some options") are takes to choose from — not "3 posts" / "three posts", a post for
        # each photo, nor one per language (the reply says so). The planner says
        # which, as a field (a digits-only read of its quote took "three" for none).
        remember_created(
            state, [r.get("post_id") for r in results if r.get("success")], per_language,
            options=per_language > 1 and len(norm.languages) == 1 and not plan.photos_one_each
            and not norm.regeneration_ids and plan.count_is_options,
        )
        if not failures:
            # A new subject's text ("from the cat text I sent above") is a new original, as a paste
            # is: none of the old one's corrections.
            new_original = pasted_source(state, plan) or bool(
                norm.regeneration_ids and plan.redo_kind == "new_subject")
            remember_redo_batch(state, prior_batch, norm.redo_ids,
                                [r.get("post_id") for r in results if r.get("success")],
                                norm.total_posts // max(len(norm.languages), 1),
                                plan.source_text, new_original, norm.correction_message)
    if may_ask and not facts_after:
        # A writer's question after its draft: one question a turn, the planner's first.
        facts_after = next((r["facts_question"] for r in results if r.get("success") and r.get("facts_question")), "")
        if facts_after:
            logger.info("[GRAPH:dispatch] the writer's facts question follows the draft")
    elif facts_after:
        logger.info("[GRAPH:dispatch] the planner's facts question follows the draft")
    language_wrote = any(r.get("success") and not r.get("own_text") for r in results)
    summary = {
        "created": created,
        "failed": len(failures),
        "failures": failures,
        "note": norm.thread_refusal_note,
        # An earlier turn's language wrote these posts: finalize says so —
        # unless every one is the user's own text kept word for word.
        "sticky_language": norm.sticky_language if language_wrote else None,
        "sticky_account": norm.sticky_account if language_wrote else None,
        # Everything the user should be told but never was: a topic we chose for
        # them, posts we archived, a count we clamped, a contract a post missed.
        # finalize renders these.
        "notes": turn_notes(
            state, plan, norm, created,
            [state.get(f"_pending_post:{r['post_id']}") for r in results
             if r.get("success") and r.get("post_id")],
            research_off=research_off,
        ) + (
            # A writer's shortfall speaks for the whole turn only when it wrote the
            # whole turn: a fan-out slot reads "15 captions" as its own gap.
            # Not beside the question after the draft: it asks for that gap.
            shortfall_notes(results) if len(results) == 1 and not facts_after else []
        ) + soft_accept_notes(results) + kept_entry_notes(state) + (  # the pick's line: create_place
            ["Your earlier variants are unchanged because the full replacement batch could not be generated."]
            if regeneration_kept else
            [f"Your earlier post{'s are' if restored > 1 else ' is'} unchanged."] if restored else []
        ),
    }
    if created and facts_after:
        # create_finalize says it after the draft; a dropped web ask is said once, by the
        # research_off turn note above.
        summary["facts_question"] = facts_after
    complete_source_request(state, plan.sub_mode, created)
    logger.info(f"[GRAPH:dispatch] done: {summary}")
    yield Event(output=summary)


async def _own_documents(state: Any, plan: Any) -> list[str]:
    """The text of this create's chat documents when it writes from the user's own text, else []."""
    if plan.sub_mode not in ("FROM_TEXT", "FORMAT"):
        return []
    from app.agents.graph.pipeline.chat_documents import create_numbers
    from app.services.chat_attachments import doc_registry

    numbers = create_numbers(state)
    return list((await doc_registry.load_texts(state, numbers)).values()) if numbers else []
