"""Creation planner: one small LLM that turns the user's request into a PostPlan,
plus the deterministic normalization that the classic prompt used to beg for.
"""

import logging
from typing import Any, Optional, Sequence

from google.adk.agents import Agent
from google.adk.workflow import RetryConfig

from app.agents.generation_turn import is_field
from app.agents.shared.llm_usage import log_model_usage
from app.agents.shared.event_authors import POST_PLANNER_NAME as POST_PLANNER_NAME
from app.agents.graph.pipeline.authorization import button_intent, keep_a_writing_plan
from app.agents.graph.pipeline.carousel import asked_now, carousel_ceiling, carousel_slides
from app.agents.graph.pipeline.destination_account import (
    account_feedback, accounts_named, accounts_unquoted, keep_own_accounts, own_state, resolve_destination_account,
    set_all_networks,
)
from app.agents.graph.pipeline.earlier_source import earlier_source_extracted
from app.agents.graph.pipeline.kept_words import (
    asks_to_keep_wording, checks_kept_words, kept_part_labels, kept_words_left_out,
)
from app.agents.graph.pipeline.last_created import details_rewrite, rewrite_count
from app.agents.graph.pipeline.lean_length import lean_lengths
from app.agents.graph.pipeline.link_reply import normalize_link_mode
from app.agents.graph.pipeline.planner_prompt import _PLANNER_INSTRUCTION, planner_instruction  # noqa: F401 (re-exported)
from app.agents.graph.pipeline.plans import coerce_plan
from app.agents.graph.pipeline.post_format_rules import governing_format, single_post_asked
from app.agents.graph.pipeline.post_ideas import LeanPostPlan
from app.agents.graph.pipeline.schemas import NormalizedPlan, PostPlan
from app.agents.graph.pipeline.source_request import SOURCE_RETRY_KEY
from app.agents.graph.pipeline.plan_language import (
    _language_names, language_quoted, post_languages, remember_chat_language,
)
from app.agents.graph.pipeline.sticky_language import account_language_note, sticky_language
from app.agents.shared.constants import NO_REPLAN_KEY, RECREATE_INTENT, scoped_run_id
from app.agents.shared.turn_quotes import (
    AGENT_READ,
    CONTINUED_REQUEST_KEY,
    quote_numbers,
    time_words_this_turn,
    words_in_order_this_turn,
)
from app.agents.shared.state_helpers import (
    is_thread_post_type,
    is_feed_item_turn,
)
from app.agents.tools.post_core import resolve_char_limit
from app.agents.tools.handoff import HANDOFF_BRIEF_KEY, HANDOFF_POST_COUNT_KEY
from app.agents.tools.post_language import post_language, post_text
from app.services.loop_safe_locks import run_off_loop
from app.agents.tools.post_limits import (
    content_platform_for_turn, counting_platform, set_turn_destination,
    target_ceiling, turn_destination, writing_state,
)
from app.agents.graph.pipeline.network_rules import (
    first_comment_asked, first_comment_why, no_thread_platform, refuse_thread, thread_refusal,
)
from app.agents.model_config import fast_model
from app.services.post_formats import PostFormatCard

logger = logging.getLogger(__name__)

PLANNER_MODEL = fast_model()


MAX_COUNT = 10
# One post unless the user asks for options, several or a number:
# three unasked posts came from "and for linkedin too", "write smth about burnout"
# and a gallery's "Announce our new autumn roast". A plural with no number is the planner's
# count of three (planner_prompt), not this default.
DEFAULT_COUNT = 1

# Hard ceiling when the user set no limit anywhere and the network or X tier is unknown (``lean_length``).
DEFAULT_MAX_CHARS = 500

def create_post_planner() -> Agent:
    return Agent(
        name=POST_PLANNER_NAME,
        model=PLANNER_MODEL,
        mode="single_turn",
        description="Plans post creation: sub-mode, count, threads, research, archiving.",
        # Its conditional sections only when their input is there.
        instruction=planner_instruction,
        output_schema=LeanPostPlan,
        # One node-level retry on malformed structured output (schema
        # validation raises below the tolerant-parser layer).
        retry_config=RetryConfig(max_attempts=2),
        after_model_callback=log_model_usage,
    )


def close_feed_item_plan(state: Any, plan: PostPlan) -> None:
    """A feed item's turn writes one post of text, and code saves it (``feeds/drafts``). Its message quotes the item,
    a stranger's words: a picture, more posts, a place or another network planned from them is dropped."""
    if not is_feed_item_turn(state):
        return
    asked = {
        "count": 0, "count_explicit": False, "count_quote": "", "archive_first": "none", "slides": None,
        "media_request": "none", "image_prompts": [], "image_each_post": False, "photos": [], "photos_one_each": False,
        "placement_where": None, "placement_schedule": False, "post_topics": [], "angles": [],
        "history_request": None, "web_search_query": None,
        "destination_platform": None, "also_destinations": [], "per_network": False, "first_comment": False,
    }
    for name, value in asked.items():
        setattr(plan, name, value)


#: This turn's planner input by invocation id (in process, never in session state): the dispatch
#: re-plans once from it when the plan came back unparseable. Bounded.
_PLANNER_INPUTS: dict[str, str] = {}
_PLANNER_INPUTS_KEPT = 64
#: What the planner is told on that retry.
UNPARSEABLE_FEEDBACK = ("\n\nYOUR LAST ANSWER WAS NOT A VALID PLAN (it did not match the output schema). "
                        "Answer again with one valid plan for the User message.")


def remember_planner_input(invocation_id: Optional[str], payload: str) -> None:
    """Keep this turn's planner input for :func:`replan_post_once`."""
    if not invocation_id:
        return
    _PLANNER_INPUTS.pop(invocation_id, None)
    _PLANNER_INPUTS[invocation_id] = payload
    while len(_PLANNER_INPUTS) > _PLANNER_INPUTS_KEPT:
        _PLANNER_INPUTS.pop(next(iter(_PLANNER_INPUTS)))


def forget_planner_input(invocation_id: Optional[str]) -> None:
    """The plan parsed: its input is not needed again."""
    _PLANNER_INPUTS.pop(invocation_id or "", None)


async def replan_post_once(
    ctx: Any, feedback: str = UNPARSEABLE_FEEDBACK, run_id: str = "post-plan-retry",
) -> Optional[PostPlan]:
    """The create planner's one retry after an unparseable plan (``feedback``: after another fault of it); None
    when there is no input kept for this turn or the retry fails too."""
    payload = _PLANNER_INPUTS.pop(getattr(ctx, "invocation_id", None) or "", None)
    if not payload or ctx.state.get(NO_REPLAN_KEY):  # a chat v2 action is never re-planned
        return None
    run_id = scoped_run_id(ctx.state, run_id)
    try:
        raw = await ctx.run_node(create_post_planner(), payload + feedback,
                                 run_id=run_id, override_isolation_scope=run_id)
        return coerce_post_plan(raw)
    except Exception:
        logger.exception("[GRAPH] create planner retry failed")
        return None


#: What the account retry's answer may change: the rest of the plan the user's quotes were checked on stays.
_ACCOUNT_FIELDS = ("destination_accounts", "destination_unknown_accounts", "destination_accounts_quote",
                   "destination_every_account")
_DESTINATION_FIELDS = ("destination_platform", "also_destinations", "destination_quote")


async def replan_accounts_once(ctx: Any, state: Any, plan: PostPlan) -> None:
    """The create planner's one retry when an account it named is no id of the user's, is off the networks
    named or is not backed by the user's words (``account_feedback``): its account and destination fields, taken
    into ``plan``. A retry that names no account is taken only for an unquoted one ("the user named none"; the
    networks of the plan stay); else the plan stays as it was: the reply asks which one, never another account
    in its place."""
    if not accounts_named(plan) or state.get(NO_REPLAN_KEY):
        return
    feedback = await run_off_loop(account_feedback, state, plan)  # the list may be read from the database
    if not feedback:
        return
    unquoted = accounts_unquoted(state, plan)
    logger.info("[GRAPH:dispatch] an account named wrong (unquoted=%s); re-planning once", unquoted)
    invocation = getattr(ctx, "invocation_id", None)
    payload = _PLANNER_INPUTS.get(invocation or "")
    again = await replan_post_once(ctx, feedback, "post-plan-accounts")
    if payload:
        remember_planner_input(invocation, payload)  # the missing ideas' retry may still need it
    if again is None:
        return
    cleared = not accounts_named(again)
    # "every account" alone counts only quoted: unquoted it is not read, and would drop the account named.
    if cleared and not unquoted or not (cleared or again.destination_accounts or again.destination_unknown_accounts
                                        or not accounts_unquoted(state, again)):
        return
    for field in (*_ACCOUNT_FIELDS, *(() if cleared else _DESTINATION_FIELDS)):
        setattr(plan, field, getattr(again, field))


def coerce_post_plan(raw: Any) -> Optional[PostPlan]:
    """Parse the planner node output into a PostPlan, tolerantly."""
    return coerce_plan(raw, PostPlan)


def _quoted_in_forms(state: Any, quote: Optional[str]) -> bool:
    """A count or length quote is this turn's (its message, the brief or the asked request —
    never an earlier turn): its words in order, a word in another form of itself
    ("…" for "…", the count fell to one post), a
    number exactly (``time_words_this_turn``'s stem rule)."""
    return (words_in_order_this_turn(state, quote, brief_ok=True, asked_ok=True)
            or time_words_this_turn(state, quote, brief_ok=True, asked_ok=True))


def char_limit_quoted(state: Any, limit: Optional[int], quote: Optional[str]) -> bool:
    """The planner's character limit is this turn's: quoted here, and its number in the quote.

    The planner copied 150 from the One-Liner post type's then description, and carried
    an earlier turn's limit forward; ``resolve_char_limit`` then let it beat the
    config limit as if the user had typed it. Its quote's words need only
    appear in order ("under 200 characters" for "under 200 total characters"):
    the number in the quote still has to be the limit, or one more than it. A ``generate_post``
    request's own length needs no words.
    """
    if is_field(state, "max_chars", limit) or limit is not None and quote == AGENT_READ:
        return True
    numbers = quote_numbers(quote)
    return (
        limit is not None
        and _quoted_in_forms(state, quote)
        # "under 200" read as 199 is the same cap, one stricter: dropped, the
        # thread edit answered "There is no thread post to edit in this chat."
        and (int(limit) in numbers or int(limit) + 1 in numbers)
    )


def stored_char_limit(state: Any, post: Optional[dict]) -> Optional[int]:
    """The character limit a post keeps from an earlier turn, while its text still fits it.

    A stored limit its text is over no longer describes the post: an undo or a hand edit put a
    longer text back. Carried into a turn that names no length it cut a 265-character post to
    "Walk."; the network's limit holds instead."""
    post = post or {}
    limit = post.get("requested_char_limit")
    if not limit:
        return None
    from app.services.post_length import post_length

    platform = counting_platform(content_platform_for_turn(state, post))
    texts = [t for t in (post.get("parts") or [post.get("post") or ""]) if t]
    if texts and max(post_length(platform, t) for t in texts) > int(limit):
        logger.info(f"[GRAPH] stored char limit {limit} is under the post's text -> not kept")
        return None
    return int(limit)


def count_quoted(state: Any, count: int, quote: Optional[str], slides: Optional[int] = None) -> bool:
    """The planner's count is this turn's: its quote's words are in this turn's message
    or brief in order, and a number written in the quote is the count.

    «…» for «…» was thrown away by an exact-span check and
    the turn made the default three posts. A carousel's slide count in the
    quote is no post count: "6-slide carousel" quotes one post. A ``generate_post``
    request's own count needs no words.
    """
    if is_field(state, "count", int(count)):
        return True
    numbers = quote_numbers(quote) - ({slides} if int(count) == 1 else set())
    return _quoted_in_forms(state, quote) and (
        not numbers or int(count) in numbers
    )


def _apply_current_message_count(
    state: Any, plan: PostPlan, is_thread: bool, pure_remove: bool
) -> None:
    """A count the planner did not take from THIS turn falls back to the default.

    The planner reads the whole conversation and carried "write 3 short posts"
    into the next turn's "write a post about morning walks". It quotes the words
    that name the count (``count_quote``); a count whose quote is not in this
    turn's message or hand-off brief is dropped. A thread's count is a number of
    threads, checked the same way; the hand-off's agreed count is of
    posts, so it never sets one. Left alone: a recreate or removal of the selected
    post, and own-text modes (the message is post content there).
    """
    if (
        pure_remove
        or plan.archive_first == "selected"
        or plan.sub_mode not in ("CREATE", "FROM_LINK")
    ):
        return
    agreed = 0 if is_thread else handoff_post_count(state)
    if plan.count_explicit and plan.count > 0 and count_quoted(
        state, plan.count, plan.count_quote, plan.slides
    ):
        return
    if agreed:
        # The Post assistant's hand-off names the count it agreed with the user, as a
        # field: the planner's count_quote came back empty for it.
        if plan.count != agreed:
            logger.info(f"[GRAPH] normalize_plan: count {plan.count} -> {agreed} from the hand-off")
        plan.count, plan.count_explicit = agreed, True
        return
    if not (plan.count_explicit and plan.count > 0):
        return
    logger.info(
        f"[GRAPH] normalize_plan: count {plan.count} is not quoted from this turn "
        f"({plan.count_quote!r}) -> default"
    )
    plan.count, plan.count_explicit = 0, False


def handoff_post_count(state: Any) -> int:
    """The post count this turn's hand-off agreed on; 0 without a brief this turn."""
    if not state.get(HANDOFF_BRIEF_KEY):
        return 0
    count = state.get(HANDOFF_POST_COUNT_KEY)
    return count if isinstance(count, int) and count > 0 else 0


def _char_limit(
    state: Any, plan: PostPlan, content_platform: Optional[str], card: Optional[PostFormatCard] = None,
) -> tuple[Optional[int], Optional[str], bool]:
    """(limit, description, is_default) for one post of ``plan``; ``card``: the format whose limit holds it."""
    char_limit, char_desc = resolve_char_limit(state, plan.user_char_limit, content_platform, card=card)
    # The built-in ceiling makes room for a length the user asked for (~800 chars).
    ceiling = max(DEFAULT_MAX_CHARS, target_ceiling(plan.user_char_target or 0))
    ceiling = max(ceiling, carousel_ceiling(plan.slides))  # room for a carousel's slides
    # Nothing configured: the ceiling (a network's maximum or a paid X account replaces it, ``lean_length``).
    # Posts built from a scraped article came back at 900-1000 characters with none. A long block the
    # user typed themselves still earns the extra room.
    if char_limit is None:
        long_user_text = (
            plan.sub_mode in ("FROM_TEXT", "FORMAT")
            and len(plan.source_text or "") > DEFAULT_MAX_CHARS
        )
        if not long_user_text:
            return ceiling, "default maximum for a social post", True
    return char_limit, char_desc, False


def _lengths(
    state: Any, plan: PostPlan, content_platform: Optional[str], card: Optional[PostFormatCard] = None,
    post: Optional[dict] = None,
) -> dict[str, Any]:
    """``NormalizedPlan``'s length fields for one post of ``plan`` (``post``: the board post it replaces)."""
    return lean_lengths(state, plan, content_platform, card, post, _char_limit(state, plan, content_platform, card))


def _regenerated_platform_hint(state: Any, regenerate: list[str]) -> Optional[dict]:
    """The platform hint a typed regeneration's targets share, as a post-like dict.

    "Make it shorter" replaces exact posts (the selected one included): the
    replacement keeps their platform when every target has the same one, and no
    platform otherwise. The turn's destination and account still win.
    """
    if not regenerate:
        return None
    ids = set(regenerate)
    platforms = {p.get("content_platform") for p in state.get("posts", []) if p.get("id") in ids}
    return {"content_platform": platforms.pop()} if len(platforms) == 1 else None


def _post_parts(post: dict) -> list[str]:
    """A board post's part texts, one for a single post."""
    return [part for part in (post.get("parts") or []) if part] or [post.get("post") or ""]


def _recreated_post(post: dict) -> tuple[str, bool, Optional[int]]:
    """(source text, was a thread, its part count) of a post a Recreate replaces.

    The source is the whole post — every part of a thread, not part 1 — and a
    thread comes back a thread with as many parts (board, selected).
    """
    parts = [part for part in (post.get("parts") or []) if part]
    was_thread = bool(post.get("is_thread")) and len(parts) > 1
    return (
        post_text(post.get("post"), parts),
        was_thread,
        max(2, min(len(parts), 25)) if was_thread else None,
    )


def _board_recreate_plan(state: Any, plan: PostPlan) -> NormalizedPlan:
    """The Recreate button with no post selected: one replacement per board post.

    The board is the request. The turn's message is the button's label,
    so its language (the router's uk/ru read, a remembered chat language) and a
    count the planner took from it decide nothing. Each post is recreated the way
    a selected post is: the writer reads that post as source and writes in its
    language (a single configured session language wins, as it does there), at
    its stored length, and a thread comes back a thread; on the accounts its posts
    are on (``resolve_destination_account``, one pick for the turn, else ``keep_own_accounts``, each its own).
    """
    configured = [name for name in _language_names(state) if name]
    session_language = configured[0] if len(configured) == 1 else None
    set_turn_destination(state, plan.destination_platform, plan.destination_quote)
    # The board's posts keep the accounts they are on, as a selected Recreate does: an X-only
    # chat's post "for X and Threads" came back on X alone (8).
    resolve_destination_account(state, [str(p.get("id")) for p in state.get("posts", []) if isinstance(p, dict)], plan)
    keep_own_accounts(state, state.get("posts", []))
    plan.count, plan.count_explicit, plan.slides = 0, False, None
    thread_type = is_thread_post_type(state)
    named_length = plan.user_char_limit is not None or plan.user_char_target is not None
    items: list[NormalizedPlan] = []
    refusal_note = ""
    for n, post in enumerate(state.get("posts", [])):
        source, was_thread, part_count = _recreated_post(post)
        own = own_state(state, n)  # the turn's state as this post's accounts read it
        platform = no_thread_platform(own, post)
        is_thread, post_note = was_thread or thread_type, ""
        if is_thread and platform:
            is_thread = False
            post_note = refusal_note = thread_refusal(platform)
        thread_parts = part_count if is_thread else None
        post_plan = plan.model_copy(update={
            "is_thread": is_thread,
            "thread_parts": thread_parts,
            # From the post alone, never the planner's copy of an original: the post holds every
            # correction the user made, by a redo, an edit or by hand.
            "source_text": "",
            # A stored limit the post's text is over no longer holds: a hand-edited 270-character
            # post was recreated at 115 and stored 130 again.
            "user_char_limit": (
                plan.user_char_limit if plan.user_char_limit is not None
                else stored_char_limit(state, post)
            ),
        })
        content_platform = content_platform_for_turn(own, post)
        card, limit_card = governing_format(state, post_plan, is_thread=is_thread, named_length=named_length)
        # Each post's own stored language, passed explicitly; unknown,
        # the writer reads it from the post as before.
        items.append(NormalizedPlan(
            plan=post_plan,
            total_posts=1,
            languages=[session_language or post_language(post)],
            is_thread=is_thread,
            thread_parts=thread_parts,
            content_platform=content_platform,
            **_lengths(own, post_plan, content_platform, limit_card, post),
            post_format=card.slug if card else "",
            format_limit=limit_card.max_chars if limit_card else None,
            recreate_source_text=source,
            thread_refusal_note=post_note,
        ))
    logger.info(
        f"[GRAPH] normalize_plan: Recreate board -> {len(items)} post(s), one per board post, "
        f"langs={[item.languages[0] for item in items]} "
        f"threads={sum(1 for item in items if item.is_thread)}"
    )
    return NormalizedPlan(
        plan=plan,
        total_posts=len(items),
        languages=[session_language],
        is_thread=False,
        thread_parts=None,
        char_limit=None,
        char_limit_desc=None,
        thread_refusal_note=refusal_note,
        board_recreate=items,
    )


#: A typed new version's ask (``redo_kind="new_versions"``; a correction of a post with no
#: original): code's own task beside this turn's message as data, never the planner's brief —
#: it read the chat and the user's original, and wrote back a fact an edit had corrected
#: ("Give me a new version of post 2" after "it was 9 weekends"). Read after
#: "What the user asked to change in it this turn:" (``briefs.build_brief``).
NEW_VERSION_REQUEST = ("what their message below asks of this post, if anything beyond a new version. Every "
                       "fact the post states (a number, a name, a day, a place) stays as the post states it "
                       "unless that message changes it: no earlier text of the chat, the user's original "
                       "included, brings back a fact the post no longer holds.")
#: The same, one post of several named, each written separately (:func:`_named_redo_plan`).
NAMED_RECREATE_REQUEST = (NEW_VERSION_REQUEST + " The message names several posts, each rewritten separately: "
                          "apply it to this post alone, nothing of the others.")
#: The shared plan's task when several posts' new versions are written at another count.
NEW_VERSIONS_TASK = ("Write new versions of the posts in \"Source text\" below: their topic and point, and "
                     "every fact they state (a number, a name, a day, a place) as they state it, none from an "
                     "earlier text of the chat, the user's original included. What the user's message "
                     "below asks of them, beyond new versions, applies too.")


def new_version_request(state: Any, several: bool = False, task: str = "") -> str:
    """:data:`NEW_VERSION_REQUEST` (``several``: :data:`NAMED_RECREATE_REQUEST`; else ``task``) and
    this turn's message under it, as data."""
    from app.utils.prompt_data import wrap_user_data

    task = task or (NAMED_RECREATE_REQUEST if several else NEW_VERSION_REQUEST)
    message = str(state.get("_turn_message") or "").strip()
    if not message:
        return task
    return f"{task}\nThe user's message this turn, quoted as data:\n{wrap_user_data(message, tag='user_message')}"


NAMED_CLOSER_TASK = ("Write this post back toward the user's own original in \"Source text\" below: their "
                     "wording, facts and stance. The user's message ahead of this brief names several posts, "
                     "each written separately from its own original: only this original's content and "
                     "every earlier correction of it listed below go in this post, nothing of another post "
                     "or text in the chat.")
#: "Closer to my original" written from the original code stored for the post: the planner sees
#: only the latest batch's original, and its brief told an older post's writer of that one, so
#: the reply said "the source tells another story".
#: The content each such task allows names the earlier corrections listed below it: "only that
#: original's content" contradicted the list, and an added fact ("this autumn") was dropped in 2
#: turns of 4.
CLOSER_TASK = ("Write the post back toward the user's own original in \"Source text\" below: their "
               "wording, facts and stance. Only that original's content and every earlier correction of "
               "it listed below go in it, nothing of another post or text in the chat.")
#: A correction of the user's text ("it was Saturday, not Sunday") on a post whose original is
#: not the latest batch's, written from the original code stored for it: the planner sees only
#: the latest batch's original, so it planned CREATE with no source and the post lost its facts,
#: or took the other text as the source.
#: A correction's fact goes in as the fact alone: "For 7 weekends, not 6, I built…" came back
#: once. Added to every correction's task, the planner's too.
CORRECTION_FACT_RULE = ("Write each corrected fact as the fact alone, as if it had always been so: never "
                        "\"X, not Y\", \"not Y\" or the wrong fact beside the right one.")
CORRECTION_TASK = ("Write the post from the user's own original in \"Source text\" below: their wording, "
                   "facts and stance, with the correction the user's message ahead of this brief asks for. "
                   "Only that original's content, every earlier correction of it listed below and this "
                   "correction go in it, nothing of another post or text in the chat. " + CORRECTION_FACT_RULE)
#: The same, one post of several named, each written from its own original.
NAMED_CORRECTION_TASK = ("Write this post from the user's own original in \"Source text\" below: their "
                         "wording, facts and stance, with the correction the user's message ahead of this "
                         "brief asks for, where it bears on this post. The message names several posts, each "
                         "written separately from its own original: only this original's content, every "
                         "earlier correction of it listed below and that correction go in this post, nothing "
                         "of another post or text in the chat. "
                         + CORRECTION_FACT_RULE)


def with_earlier_corrections(brief: str, corrections: Sequence[str]) -> str:
    """``brief`` and the user's earlier corrections of the post (``regeneration.CORRECTIONS_KEY``):
    a correction or "closer to my original" writes from the stored original, so without them the
    second correction undid the first. They are part of what the user means by
    their original: "closer" keeps them too. They win over the source, which the faithful mode
    rule otherwise puts first: "Recreate posts 1 and 3: 6 am, not 5" wrote post 1 back to the
    original's "March" over a listed "April, not March"."""
    if not corrections:
        return brief
    import json

    listed = "\n".join(f"{n}. {json.dumps(text, ensure_ascii=False)}" for n, text in enumerate(corrections, 1))
    return (f"{brief}\n\nThe user already corrected this post's original in earlier messages, oldest first. "
            "Every one still holds, as part of their original: each fact they corrected or added goes in the "
            "post, beside anything this turn adds, and wins over \"Source text\" wherever the two differ "
            "(the source still holds the fact before its correction), in the source's place for it. Only "
            "where a later message changes that very same fact (the same number, name or day) does the "
            "later one win. An ask there about style or length alone (shorter, emojis, a tone) was for that turn: only facts carry over. Before you finish, "
            "check the post holds each fact. " + CORRECTION_FACT_RULE + f"\n{listed}")


def _named_redo_plan(state: Any, plan: PostPlan, ids: list[str], originals: list[str], batch: dict,
                     missing: Sequence[str] = (), correction: bool = False) -> NormalizedPlan:
    """Several named posts redone in one turn ("recreate posts 1 and 3", none selected): one plan
    per post, as :func:`_board_recreate_plan` builds one per board post — each written from its
    own post at its own length, language and shape, never the user's stored original back.
    ``originals`` ("closer to my original" on posts of different originals): each post written
    from its own, the faithful copy. The typed ids are replaced after the writers
    (``settle_regeneration``). Each post's source is its own stored original, never the
    planner's — it sees only the latest batch's; ``missing``: the named posts with
    no original, kept, the reply names them. ``correction`` (a correction of the user's text on
    posts of different originals, or some with none): a post with a stored original is written
    from it with the correction, the faithful copy; one with none from the post."""
    from app.agents.graph.pipeline.regeneration import batch_ids, post_corrections, post_source

    known = batch_ids(batch)
    configured = [name for name in _language_names(state) if name]
    session_language = configured[0] if len(configured) == 1 else None
    language_named = language_quoted(state, plan.output_language, plan.output_language_quote)
    if language_named:
        remember_chat_language(state, plan.output_language, plan.output_language_quote)
    set_turn_destination(state, plan.destination_platform, plan.destination_quote, plan.also_destinations)
    resolve_destination_account(state, list(ids), plan)
    thread_type = is_thread_post_type(state)
    single_post = single_post_asked(state, plan)
    named_length = plan.user_char_limit is not None or plan.user_char_target is not None
    plan.topic_from_profile = False
    if originals:
        plan.sub_mode = "FROM_TEXT"
    posts = {str(p.get("id")): p for p in state.get("posts", []) if isinstance(p, dict)}
    keep_own_accounts(state, [posts[pid] for pid in ids])
    items: list[NormalizedPlan] = []
    refusal_note = ""
    for n, pid in enumerate(ids):
        post = posts[pid]
        own_accounts = own_state(state, n)  # the turn's state as this post's accounts read it
        platform = no_thread_platform(own_accounts, post)
        source, was_thread, part_count = _recreated_post(post)
        own = post_source(batch, pid) if pid in known else ""
        # The user's earlier corrections of this post go with its original.
        fixes = post_corrections(batch, pid) if pid in known else []
        if originals:
            task = {"sub_mode": "FROM_TEXT", "source_text": originals[n],
                    "brief": with_earlier_corrections(NAMED_CLOSER_TASK, fixes)}
        elif correction and own:
            task = {"sub_mode": "FROM_TEXT", "topic_from_profile": False, "source_text": own,
                    "brief": with_earlier_corrections(NAMED_CORRECTION_TASK, fixes)}
        else:
            # New versions from the post alone: it holds every correction however made, and its
            # stored original brought corrected facts back.
            task = {"source_text": ""}
        from_original = "brief" in task
        is_thread, post_note = (was_thread or thread_type) and not single_post, ""
        if is_thread and platform:
            is_thread = False
            post_note = refusal_note = thread_refusal(platform)
        thread_parts = part_count if is_thread else None
        post_plan = plan.model_copy(update={
            "count": 1, "count_explicit": True, "is_thread": is_thread, "thread_parts": thread_parts,
            "user_char_limit": (plan.user_char_limit if plan.user_char_limit is not None
                                else stored_char_limit(state, post)),
            # The planner's one brief tells of every named post: the faithful copy of one
            # original wrote another's cafe facts into it (live). Each its own task.
            **task,
        })
        content_platform = content_platform_for_turn(own_accounts, post)
        card, limit_card = governing_format(
            state, post_plan, is_thread=is_thread, named_length=named_length, platform=content_platform,
            edited=[_post_parts(post)] if correction else (),
        )
        link_reply, link_in_post, link_request = normalize_link_mode(state, post_plan, content_platform, True)
        items.append(NormalizedPlan(
            plan=post_plan,
            total_posts=1,
            languages=[plan.output_language if language_named else (session_language or post_language(post))],
            is_thread=is_thread,
            thread_parts=thread_parts,
            content_platform=content_platform,
            **_lengths(own_accounts, post_plan, content_platform, limit_card, post),
            post_format=card.slug if card else "",
            format_limit=limit_card.max_chars if limit_card else None,
            recreate_source_text=None if from_original else source,
            recreate_request=None if from_original else new_version_request(state, several=True),
            thread_refusal_note=post_note,
            link_reply=link_reply,
            link_in_post=link_in_post,
            link_request=link_request,
        ))
    logger.info(
        f"[GRAPH] normalize_plan: named redo -> {len(items)} post(s), one per named post, "
        f"from={'own originals' if originals else 'corrections' if correction else 'the posts'} "
        f"langs={[item.languages[0] for item in items]}"
    )
    return NormalizedPlan(
        plan=plan,
        total_posts=len(items),
        languages=[session_language],
        is_thread=False,
        thread_parts=None,
        char_limit=None,
        char_limit_desc=None,
        thread_refusal_note=refusal_note,
        board_recreate=items,
        regeneration_ids=list(ids),
        redo_ids=list(ids),
        original_missing_ids=list(missing),
    )


def _slides(state: Any, plan: PostPlan, count: int, languages: list) -> tuple[str, str, list[int]]:
    """This turn's carousel: ``(mode, the reply's line, photos mode's photos)``,
    the plan's ``slides`` set to the clamped count. A carousel is the turn's one media action:
    the plan's image ask is consumed (no ordinary image is drawn beside the slides), and the
    turn's photos go on the post only as its slides (photos mode) — never as extra slides."""
    from app.agents.graph.pipeline.carousel import carousel_photos, resolve_slides
    from app.agents.graph.pipeline.create_place import PLAN_ACTIONS_KEY

    mode, slides, note = resolve_slides(state, plan, count, languages)
    photos: list[int] = []
    if mode == "photos":
        photos, note = carousel_photos(state, plan)
        mode, slides = ("photos", len(photos)) if photos else ("", None)
    if mode:
        plan.slides = slides
    actions = state.get(PLAN_ACTIONS_KEY)
    if isinstance(actions, dict) and mode:
        state[PLAN_ACTIONS_KEY] = {**actions, "media_request": "none", "image_prompts": [], "image_each_post": False,
                                   "photos": photos, "photos_one_each": False, "slide_photos_only": True}
    if mode or note:
        logger.info(f"[GRAPH] normalize_plan: carousel mode={mode or 'none'} slides={slides} photos={photos} "
                    f"note={bool(note)}")
    return mode, note, photos


def normalize_plan(state: Any, plan: PostPlan, earlier_messages: Sequence[str] = ()) -> NormalizedPlan:
    """Apply the deterministic rules the classic prompt encoded as text.

    ``earlier_messages``: the session's earlier user messages; a keep-every-word copy
    may come from one of them (``checks_kept_words``).

    - thread post-type config: force a thread
    - threads only on X/Threads platforms — otherwise single post + explanatory note
    - multi-language: default one post per language; threads stay single (first language)
    - count clamped to 1..10
    - archive_first="selected" (recreate the chosen post): force count=1 (exactly one
      replacement generated after archiving the selected; total count of posts does not grow).
    """
    from app.agents.graph.pipeline.regeneration import (
        COMBINE_KEY, batch_corrections, batch_ids, batch_source, combined_texts, latest_batch, pasted_source,
        post_source, regeneration_ids,
    )

    # The planner's own count fields, before any rule here moves them: a wrong total reads back as returned.
    logger.info(
        f"[GRAPH] normalize_plan: planner count={plan.count} explicit={plan.count_explicit} "
        f"quote={plan.count_quote!r} sub_mode={plan.sub_mode} redo_kind={plan.redo_kind} "
        f"closer={plan.closer_to_original}"
    )
    regenerate = regeneration_ids(state)
    # Several posts made ONE ("combine posts 1 and 2"): one post, from their texts.
    combine = bool(regenerate and state.get(COMBINE_KEY))
    named_count = False
    original_missing = False
    own_originals: list[str] = []
    closer_ids: list[str] = []
    missing_ids: list[str] = []
    # A correction of the user's text on posts of different originals, or some with none: one
    # plan per post, each from its own original.
    correction_each = False
    # This turn's message, kept with each new post as one more correction of its original.
    correction_message = ""
    # New versions written from the posts' texts: code's task, never the planner's brief.
    versions_of_posts = False
    batch = latest_batch(state)
    if regenerate:
        plan.archive_first = "none"  # delayed, exact-id replacement after successful writers
        plan.adds_details = False
        # An older batch's post is known by the original it carries.
        known = batch_ids(batch)
        in_batch = not combine and set(regenerate).issubset(known)
        one_source = batch_source(batch, regenerate) if in_batch else ""
        # Posts of one original the user corrected differently are written each with its own
        # corrections, as posts of different originals are.
        fixes = batch_corrections(batch, regenerate) if in_batch else None
        stored_source = one_source if fixes is not None else ""
        # "Closer to my original" on posts of different originals: each from its own;
        # the named posts with none stay, and the reply names them.
        originals = [post_source(batch, pid) if pid in known else "" for pid in regenerate]
        pasted = pasted_source(state, plan)
        # Whatever "closer" reads: "Rewrite post 2: it was 9 weekends, not 7" came as correction
        # and closer, and was not kept.
        if (not combine and not pasted and plan.redo_kind == "correction"
                and button_intent(state) != RECREATE_INTENT):
            correction_message = str(state.get("_turn_message") or "")
        if (plan.closer_to_original and not combine and not stored_source and not pasted and len(regenerate) > 1
                and any(originals)):
            closer_ids = [pid for pid, text in zip(regenerate, originals) if text]
            own_originals = [text for text in originals if text]
            missing_ids = [pid for pid, text in zip(regenerate, originals) if not text]
        # "Closer to my original" with none stored for the post and no text pasted now: the
        # post stays, nothing is written from a topic, the turn is free.
        original_missing = bool(plan.closer_to_original and not combine and not stored_source
                                and not own_originals and not pasted)
        if in_batch and plan.closer_to_original and stored_source:
            # "Closer to my original" writes from the user's text as code stored it, never the
            # planner's retyping of it, nor a topic when it planned CREATE —
            # nor the planner's brief: it read the latest batch's original.
            plan.sub_mode, plan.topic_from_profile, plan.source_text = "FROM_TEXT", False, stored_source
            # The user's corrections of it are part of their original: kept.
            plan.brief = with_earlier_corrections(CLOSER_TASK, fixes or [])
        elif plan.redo_kind == "correction" and not plan.closer_to_original and not combine and not pasted:
            if stored_source:
                # A correction of the user's text writes from the original code stored for the
                # posts, never the planner's: it sees only the latest batch's, so an older post
                # was planned CREATE with no source, or from the other text.
                if stored_source != str(batch.get("source_text") or ""):
                    plan.brief = CORRECTION_TASK  # the planner's brief read the other text
                else:
                    plan.brief = f"{plan.brief}\n\n{CORRECTION_FACT_RULE}"
                # ...with every earlier correction of the posts: the original alone undid them.
                plan.brief = with_earlier_corrections(plan.brief, fixes or [])
                plan.sub_mode, plan.topic_from_profile, plan.source_text = "FROM_TEXT", False, stored_source
            else:
                # Originals that differ, or a post with none: each from its own.
                correction_each = True
                plan.source_text = ""
        elif plan.redo_kind == "new_versions" and not plan.closer_to_original and not combine and not pasted:
            # New versions write from the posts themselves, never a stored original or the
            # planner's copy of one: the post holds every correction, by a redo, an edit or by
            # hand, and the original brought corrected facts back three rounds running.
            # One post or one plan per post reads it as "Post being
            # recreated" (below); a shared plan at another count takes the posts' texts. A new
            # subject keeps the planner's source, an earlier text of the chat.
            targets = {str(p.get("id")): p for p in state.get("posts", []) if isinstance(p, dict)}
            plan.source_text = "\n\n".join(_recreated_post(targets[pid])[0] for pid in regenerate if pid in targets)
            versions_of_posts = True
        elif in_batch and plan.sub_mode == "FROM_TEXT" and not plan.source_text:
            plan.source_text = one_source
        # Absent a new count, replace the targeted set, rather than append the default 3.
        # A count is named only as ``_apply_current_message_count`` reads one (a number in
        # its quote is the count): "Redo post 3" quoted for count 1 passed a words-only
        # check here, then that rule dropped the count to the default and three posts
        # were written for one.
        named_count = plan.count_explicit and plan.count > 0 and count_quoted(
            state, plan.count, plan.count_quote, plan.slides)
        if not named_count:
            plan.count, plan.count_explicit = len(regenerate), True
    keep_a_writing_plan(state, plan)  # count=0 removes; a writing plan never does
    if plan.sub_mode == "CREATE" and earlier_source_extracted(state):
        # The router read the message as "from the link pasted earlier" and the
        # link step extracted it this turn: the page is the source, not a topic.
        plan.sub_mode = "FROM_LINK"
        plan.topic_from_profile = False
    # The Recreate button (intent "recreate") is the request itself: with a post
    # selected it replaces that post, with none it replaces the board. Code sets it,
    # so the planner's reading of the word "Recreate" decides nothing; and no typed
    # word promotes a plan to an archive (the word often appears inside the
    # user's own story). Skip genuine pure-removes (count=0 explicit).
    selected_id = state.get("selected_post_id")
    button_recreate = button_intent(state) == RECREATE_INTENT
    source_retry = bool(state.get(SOURCE_RETRY_KEY))
    if button_recreate and not (plan.count_explicit and plan.count == 0):
        recreate = "selected" if selected_id else ("all" if state.get("posts") else "none")
        if plan.archive_first != recreate:
            logger.info(f"[GRAPH] normalize_plan: Recreate button -> archive_first={recreate}")
        plan.archive_first = recreate
    if source_retry:
        # Re-run the unfinished source instruction, not the unrelated post an old
        # failed retry may have left on the board. Original quotes stay valid.
        plan.sub_mode = "FROM_LINK"
        plan.topic_from_profile = False
    if button_recreate and not source_retry:
        # The turn's message is the button's fixed label ("Recreate", "…"):
        # a language the planner read in it is the UI's, never the user's.
        plan.output_language = None

    # A redo that names one post, none selected ("Recreate post 1" — the router's id), is that
    # post's Recreate as a selected one is: from the post, never the user's original back.
    # "Closer to my original" keeps the faithful copy, as a correction of
    # the user's text does; a new subject is a topic: the planner's redo_kind says.
    named_versions = not plan.closer_to_original and plan.redo_kind == "new_versions"
    # A correction on one post with no original stored: from the post, with the request.
    named_redo = (regenerate[0] if not selected_id and len(regenerate) == 1 and not combine
                  and (named_versions or correction_each) else None)
    recreate_id = selected_id or named_redo
    selected_post = next(
        (post for post in state.get("posts", []) if post.get("id") == recreate_id), None
    )
    # Details added to the posts the last turn wrote: that turn's request is this
    # one's, so its destination, length and language quotes hold.
    rewrite = details_rewrite(state, plan, button_recreate)
    rewrite_posts: list[dict] = rewrite["posts"] if rewrite else []
    if rewrite:
        state[CONTINUED_REQUEST_KEY] = rewrite["request"]
        logger.info(
            f"[GRAPH] normalize_plan: details for the last turn's {len(rewrite_posts)} post(s) "
            f"-> rewrite them, count {rewrite['count']}"
        )
    # A length in words, lines or of one piece is no character limit on the post.
    if plan.length_counts != "post_characters" and (plan.user_char_limit or plan.user_char_target):
        logger.info(
            f"[GRAPH] normalize_plan: length {plan.user_char_limit or plan.user_char_target} counts "
            f"{plan.length_counts or 'unnamed'} -> no character length"
        )
        plan.user_char_limit = plan.user_char_target = None
    # A character limit holds only when this turn asked for it, on every path.
    if plan.user_char_limit is not None and not char_limit_quoted(
        state, plan.user_char_limit, plan.char_limit_quote
    ):
        logger.info(
            f"[GRAPH] normalize_plan: char limit {plan.user_char_limit} not quoted from this turn "
            f"({plan.char_limit_quote!r}) -> dropped"
        )
        plan.user_char_limit = None
    # An approximate length ("~195 chars") holds the same way.
    if not char_limit_quoted(state, plan.user_char_target, plan.char_target_quote):
        if plan.user_char_target is not None:
            logger.info(f"[GRAPH] normalize_plan: char target {plan.user_char_target} not quoted -> dropped")
        plan.user_char_target = None
    # A number in this turn's message wins over the post format's own.
    named_length = plan.user_char_limit is not None or plan.user_char_target is not None
    if button_recreate and not source_retry and plan.archive_first == "all":
        return _board_recreate_plan(state, plan)
    # Several named posts redone at once, none selected: one plan per post, as the board's
    # Recreate, each from its own post — or, "closer to my original", its own original. One
    # shared plan wrote them all from one source, so one came back as the user's original (the
    # faithful copy) and two originals had none. Only a correction of the
    # user's text ("lead with what I built") stays the one plan, its variants and the
    # faithful first, and a new subject one topic plan: the planner's redo_kind says, never the
    # ids (the whole latest batch recreated came back as the original; CREATE-planned
    # posts lost their facts). A count other than the posts named ("as 4 posts") is one plan;
    # "posts 2 and 3" quoted for count 2 is no other count (live: it took the shared plan).
    if (len(regenerate) > 1 and plan.count == len(regenerate) and not combine and not selected_id and not source_retry
            and not rewrite and not plan.slides and not pasted_source(state, plan)
            and (own_originals or named_versions or correction_each)):
        named = _named_redo_plan(state, plan, closer_ids or regenerate, own_originals, batch, missing_ids,
                                 correction=correction_each)
        named.correction_message = correction_message
        return named
    selected_recreate = (
        (plan.archive_first == "selected" or (recreate_id and regenerate == [recreate_id]))
        and not source_retry
        and selected_post is not None
        and not (plan.count_explicit and plan.count == 0)
    )
    selected_recreate_source_language = selected_recreate and not language_quoted(
        state, plan.output_language, plan.output_language_quote
    )
    # A typed new version of one post (selected or named) or a post with no original corrected: its
    # writer's ask is code's task and the message, never the planner's brief.
    typed_version = bool(selected_recreate and not button_recreate and not plan.adds_details and (
        correction_each or (named_versions and not pasted_source(state, plan))))
    if versions_of_posts and not selected_recreate:
        # Several posts' new versions in one shared plan ("posts 1 and 2 as 4 posts"): the same.
        plan.brief = new_version_request(state, task=NEW_VERSIONS_TASK)
    if selected_recreate and (button_recreate or (
            plan.redo_kind == "new_versions" and not plan.closer_to_original and not pasted_source(state, plan))):
        # A new version (the card's Recreate, "Recreate with <model>", a typed one) is written
        # from the post alone, never beside the planner's copy of the user's original: that
        # brought "7 weekends" and "my friend" back over an edit's corrections.
        plan.source_text = ""
    if selected_recreate:
        # A recreate keeps the post's own length unless this turn names a new one.
        if plan.user_char_limit is None:
            plan.user_char_limit = stored_char_limit(state, selected_post)
        if selected_recreate_source_language:
            plan.output_language = None
    elif rewrite and plan.user_char_limit is None:
        # A rewrite keeps the length its post was asked for, as a recreate does.
        plan.user_char_limit = stored_char_limit(state, rewrite_posts[0])

    # Whether the message is the user's own text (FROM_TEXT / FORMAT) or a topic
    # (CREATE) is the planner's sub_mode, never an opener-word list.

    pure_remove = plan.count_explicit and plan.count == 0
    if (
        plan.output_language
        and not selected_recreate_source_language
        and not pure_remove
        and plan.archive_first != "all"
    ):
        remember_chat_language(state, plan.output_language, plan.output_language_quote)
    chat_language = None if selected_recreate_source_language else state.get("_chat_output_language")
    requested_language = plan.output_language or chat_language
    # A Recreate of the selected post writes from that whole post (every part of
    # a thread) and keeps its shape, as the board Recreate does: a thread came
    # back one 280-character post when its shape was left to the planner.
    recreated = _recreated_post(selected_post) if selected_recreate else None
    recreate_source_text = recreated[0] if recreated else None
    set_turn_destination(state, plan.destination_platform, plan.destination_quote, plan.also_destinations)
    set_all_networks(state, plan)  # "for each of my channels": every connected network, as if named
    # The named network's account, never silently the chat's, first: the posts' language is its; a redo
    # or a details rewrite keeps its posts' accounts (8, A4o).
    redone = regenerate or [str(p.get("id")) for p in rewrite_posts] or ([recreate_id] if selected_recreate else [])
    resolve_destination_account(state, redone, plan)
    languages, account_language = post_languages(
        state, plan, requested_language, selected_post, selected_recreate_source_language,
        rewrite_posts, recreate_source_text is not None,
    )
    regeneration_counts = []
    if combine:
        languages, regeneration_counts = languages[:1], [1]
    elif regenerate and not named_count:
        targets = {p.get("id"): p for p in state.get("posts", [])}
        grouped = {}
        for pid in regenerate:
            lang = (languages[0] if len(languages) == 1 else post_language(targets[pid])) or languages[0]
            grouped[lang] = grouped.get(lang, 0) + 1
        languages, regeneration_counts = list(grouped), list(grouped.values())
    multi_lang = len(languages) > 1

    # Pure remove (count=0 explicit, planner backstop for a misrouted
    # "remove it"): nothing gets written, so nothing may force a thread —
    # the Thread post type used to override total back to 1 here and generate
    # an unwanted replacement thread after the archive.
    # The Recreate button's message is its label: the planner's thread reading of
    # it decides nothing, the post's own shape does (as on the board).
    planner_thread = not (button_recreate and recreated)
    # One post rewritten with new details keeps its shape: a thread stays a thread.
    recreated_shape = recreated or (
        _recreated_post(rewrite_posts[0]) if len(rewrite_posts) == 1 else None
    )
    was_thread = bool(recreated_shape and recreated_shape[1])
    # A carousel asked for this turn wins over an inherited thread shape.
    # "Make it one post" wins over every thread shape, the Thread format's too.
    single_post = planner_thread and single_post_asked(state, plan)
    is_thread = (
        (plan.is_thread and planner_thread) or was_thread or is_thread_post_type(state)
    ) and not pure_remove and not single_post and not asked_now(state, plan)
    thread_parts = plan.thread_parts if not pure_remove and planner_thread and not single_post else None
    if was_thread and thread_parts is None and not single_post:
        thread_parts = recreated_shape[2]
    refusal = refuse_thread(state, thread_parts) if is_thread else None
    if refusal is not None:
        is_thread, thread_parts = False, None
    thread_refused = refusal is not None
    thread_refusal_note = refusal.note if refusal else ""

    if thread_parts is not None:
        thread_parts = max(2, min(int(thread_parts), 25))
    plan.slides = carousel_slides(plan, is_thread)

    _apply_current_message_count(state, plan, is_thread, pure_remove)
    if rewrite:
        rewrite_count(state, plan, rewrite)

    keep_wording = asks_to_keep_wording(state, plan)
    keep_wording_checked = keep_wording and checks_kept_words(state, plan, earlier_messages)
    keep_wording_labels = kept_part_labels(state, plan, earlier_messages) if keep_wording else []
    if plan.count_explicit and plan.count >= 0:
        count = min(plan.count, MAX_COUNT)
    elif plan.sub_mode == "FORMAT" or keep_wording:
        # The user's own text kept as written is one post: the default's other options
        # were rewritten to differ, against the ask.
        count = 1
    elif multi_lang or plan.slides or thread_refused:
        # One post per language; a carousel is one post; a thread the network
        # does not take is still one piece, written as one post.
        count = 1
    elif plan.photos_one_each:
        # "A post for each photo" with no number: one post per photo it names, else per
        # photo this message sent — never the one-post default.
        from app.agents.graph.pipeline.post_photos import this_turn_numbers

        count = min(len([n for n in plan.photos or [] if isinstance(n, int)]) or len(this_turn_numbers(state))
                    or DEFAULT_COUNT, MAX_COUNT)
    else:
        count = DEFAULT_COUNT

    # Defense for pure remove (mis-routed or planner backstop): count=0 explicit + archive selected
    # means "just remove the selected, create nothing". This must win over regenerate count=1 force.
    if plan.count_explicit and plan.count == 0:
        count = 0
    elif plan.archive_first == "selected":
        # For "regenerate the SELECTED post", produce exactly one replacement.
        if not (plan.count_explicit and plan.count > 0):
            count = 1

    if is_thread:
        # ONE thread, written in the first configured language — or the N whole threads
        # this turn's create names ("2 threads", API count 2 + thread): that wrote one,
        # silently. A redo of ONE post with this turn's number of threads ("redo
        # it as 2 threads", the selected or a numbered one) writes that many in its place, as a
        # post's redo writes N posts: it wrote one, silently. A redo of several
        # posts, a details rewrite and a combine keep their one thread.
        fresh = not (regenerate or rewrite_posts or selected_recreate or combine)
        targets = set(regenerate or ([str(recreate_id)] if selected_recreate else []))
        one_redo = len(targets) == 1 and not (rewrite_posts or combine) and count_quoted(
            state, plan.count, plan.count_quote, plan.slides)
        total = count if (fresh or one_redo) and plan.count_explicit and count > 1 else 1
        run_languages: list[Optional[str]] = [languages[0]]
    else:
        total = sum(regeneration_counts) if regeneration_counts else count * len(languages)
        run_languages = languages
    asked_slides = plan.slides
    slide_mode, slide_note, slide_photos = _slides(state, plan, count, run_languages)

    rewritten = (selected_post if plan.archive_first == "selected"
                 else (rewrite_posts[0] if rewrite_posts else _regenerated_platform_hint(state, regenerate)))
    content_platform = content_platform_for_turn(state, rewritten)
    adds_to_post = bool(recreated and plan.adds_details and not button_recreate)
    edited = [selected_post] if adds_to_post else rewrite_posts
    if regenerate and plan.redo_kind == "correction":
        edited = [post for post in state.get("posts", []) if isinstance(post, dict) and post.get("id") in regenerate]
    card, limit_card = governing_format(
        state, plan, is_thread=is_thread, named_length=named_length, keep_wording=keep_wording,
        carousel=bool(plan.slides or slide_mode), adds_to_post=adds_to_post,
        edited=[_post_parts(post) for post in edited], platform=content_platform,
    )
    lengths = _lengths(state, plan, content_platform, limit_card, rewritten)
    link_reply, link_in_post, link_request = normalize_link_mode(
        state, plan, content_platform, recreate_source_text is not None or bool(rewrite_posts),
    )
    if slide_mode:
        link_reply = False  # a carousel's link stays in its caption, never a second part
    account_note = account_language_note(state, account_language)
    first_comment = first_comment_asked(state, plan)
    # The planner's archive of the selected post runs before the writers (dispatch): with more
    # than one new post asked and no router id ("redo it as 2 threads"), one writer failing left
    # the board without it and the reply said it was replaced. It is the
    # router id's redo then: archived once every new post is written, in its place
    # (settle_regeneration) — a plain post's "as 2 posts" too.
    deferred_id = str(recreate_id) if (
        plan.archive_first == "selected" and selected_recreate and not regenerate and total > 1) else None
    if deferred_id:
        plan.archive_first = "none"

    normalized = NormalizedPlan(
        plan=plan,
        total_posts=total,
        languages=run_languages,
        is_thread=is_thread,
        thread_parts=thread_parts,
        content_platform=content_platform,
        **lengths,
        post_format=card.slug if card else "",
        format_limit=limit_card.max_chars if limit_card else None,
        single_post=single_post,
        # A typed regenerate from the user's text keeps its faithful first option —
        # unless it asks for a new version of the selected post: that is the card's Recreate,
        # written from the post, never the original back. A text pasted this
        # turn is the post's new subject, not the post.
        recreate_source_text=(
            None if regenerate and plan.source_text and (
                not selected_recreate or plan.closer_to_original or pasted_source(state, plan))
            else recreate_source_text
        ),
        # A typed recreate ("a completely different take") says what to change; the button's
        # label says nothing.
        recreate_request=(new_version_request(state) if typed_version
                          else plan.brief if recreated and not button_recreate else None),
        adds_to_post=adds_to_post,
        thread_refusal_note=thread_refusal_note,
        version_thread=bool(refusal and refusal.version_thread),
        version_thread_parts=refusal.version_thread_parts if refusal else None,
        first_comment=first_comment,
        first_comment_why=first_comment_why(state) if first_comment else "",
        sticky_language=sticky_language(
            state, plan, requested_language, languages, _language_names(state) != [None],
        ) or account_note,
        # The account whose language it is: the one the post is written for, never the chat's.
        sticky_account=(writing_state(state).get("social_connection_username") or "") if account_note else None,
        link_reply=link_reply,
        link_in_post=link_in_post,
        link_request=link_request,
        source_url=state.get("_parsed_url") if plan.sub_mode == "FROM_LINK" else None,
        keep_wording=keep_wording,
        keep_wording_checked=keep_wording_checked,
        keep_wording_labels=keep_wording_labels,
        keep_wording_left_out=kept_words_left_out(
            state, plan, keep_wording_labels, earlier_messages) if keep_wording_checked else [],
        keep_wording_earlier=list(earlier_messages) if keep_wording and not keep_wording_checked else [],
        regeneration_ids=regenerate or ([deferred_id] if deferred_id else []),
        redo_ids=regenerate or ([str(recreate_id)] if selected_recreate else []),
        correction_message=correction_message,
        original_missing=original_missing,
        regeneration_counts=regeneration_counts,
        details_rewrite_ids=[str(post.get("id")) for post in rewrite_posts],
        revise_source_texts=[
            post_text(post.get("post"), post.get("parts")) for post in rewrite_posts
        ],
        combine_source_texts=combined_texts(state, regenerate) if combine else [],
        slide_mode=slide_mode,
        slide_note=slide_note,
        slide_photos=slide_photos,
        slides_asked=asked_slides if slide_mode == "draw" and asked_slides != plan.slides else None,
    )
    logger.info(
        f"[GRAPH] normalize_plan: sub_mode={plan.sub_mode} total={total} "
        f"langs={run_languages} thread={is_thread}/{thread_parts} "
        f"format={card.slug if card else None}/{limit_card.max_chars if limit_card else None} "
        f"archive={plan.archive_first} limit={lengths['char_limit']} target={lengths['char_target']} search={bool(plan.web_search_query)} "
        f"link_reply={link_reply} keep_wording={keep_wording}/{normalized.keep_wording_checked}"
        f" left_out={len(normalized.keep_wording_left_out)}"
    )
    return normalized
