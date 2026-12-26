"""``create_place``: what a create turn does with the posts it wrote.

Runs between ``create_dispatch`` and ``create_finalize`` (``dispatch.py`` is at its
line cap). Two jobs, both from structured facts only:

* **placement** — the plan's ``placement`` (the kind code combines from the
  planner's ``placement_where`` and ``placement_schedule``) when its quote is this turn's words,
  else the server-written ``placement_default`` of an AI app's chat:
  ``services/studio_placement`` saves the posts and dates or schedules them. The
  reply gets one line per outcome (English; ``create_finalize`` localizes it) and
  a receipt card each, logged like the SCHEDULE branch's
  (``schedule_finalize.log_cards``);
* **the chat's photos** — the plan's ``photos`` (else this turn's) go onto the
  new posts first (``post_photos``), so a placement that saves or schedules them
  copies the media with the text;
* **an image ask** — ``media_request == "generate"`` ("a post with an image"): the
  pictures asked for (:func:`image_cards`: one per ``image_prompts`` sentence, else the one
  ``image_prompt``; ``image_each_post`` one for each new post in order, else all on the
  first; at most ``image_draw.MAX_DRAWS``, the rest said; a missing prompt from the
  plan's subject, :func:`fallback_image_prompt`, else the post's opening words; the chat
  photos they start from, ``image_photos``; the user's model and shape) are queued for
  ``create_draw`` (``image_draw``), which draws them after the posts are written and
  puts each on its post.

``dispatch`` leaves the plan's fields in :data:`PLAN_ACTIONS_KEY`
(:func:`remember_plan_actions`); this node reads and clears them.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, Optional

from google.adk.agents.context import Context
from google.adk.events import Event

from app.agents.graph.pipeline.image_offer_card import (
    OFFER_PROMPT_CHARS, as_examples, build_card, capped, chat_photo_refs, room_on, undrawn_tier_line, without_copies,
)
from app.agents.graph.pipeline import post_media
from app.agents.graph.pipeline.last_created import PENDING_CREATED_KEY
from app.agents.shared.turn_quotes import remember_account_ask

logger = logging.getLogger(__name__)

#: The create plan's placement and image fields, for this turn's ``create_place``.
PLAN_ACTIONS_KEY = "_turn_plan_actions"
#: This create's posts are scheduled by a later step of the batch, never here: it changes them first
#: (``agent_v2/placed_later``).
PLACE_LATER_KEY = "_turn_place_later"
_FIELDS = (
    "placement", "placement_where", "placement_schedule", "placement_quote", "placement_at", "placement_times", "placement_at_quote", "placement_hour_quote", "placement_from", "placement_from_quote",
    "placement_until", "placement_posts", "placement_posts_quote",
    "image_prompt", "image_prompt_verbatim", "media_request", "image_quote",
    "photos", "photos_one_each", "image_photos", "image_example_photos", "image_prompts", "image_each_post",
    "image_aspect",
)
#: Each planned post's own fallback picture, for an image for each post with no sentences.
_POST_PROMPTS = "post_image_prompts"
#: The language the plan's image prompts are in (:func:`prompt_language`).
_PROMPT_LANGUAGE = "image_prompt_language"


def remember_plan_actions(state: Any, plan: Any) -> None:
    """Stash the plan's placement and image fields for ``create_place`` (None clears).
    An image ask the planner left without a prompt gets :func:`fallback_image_prompt`."""
    from app.agents.graph.pipeline.carousel import STAGE_KEY
    from app.agents.graph.pipeline.carousel_draw import DECK_KEY

    state[STAGE_KEY] = None  # this turn's carousel, staged by its writer
    state[DECK_KEY] = None
    if plan is None:
        state[PLAN_ACTIONS_KEY] = None
        return
    fields = {name: getattr(plan, name, None) for name in _FIELDS}
    if fields.get("media_request") == "generate" and not fields.get("image_prompt"):
        fields["image_prompt"] = fallback_image_prompt(plan)
    fields[_POST_PROMPTS] = _post_prompts(plan)
    fields[_PROMPT_LANGUAGE] = prompt_language(state, plan)
    state[PLAN_ACTIONS_KEY] = fields


def _post_prompts(plan: Any) -> list[str]:
    angles = [a for a in getattr(plan, "angles", None) or [] if isinstance(a, str) and a.strip()]
    return [_subject_prompt(a) for a in angles]


def remember_post_prompts(state: Any, plan: Any) -> None:
    """The plan's ideas came after :func:`remember_plan_actions` (``post_ideas.replan_ideas``): the image
    prompts that read them, a missing one included, are written again."""
    fields = state.get(PLAN_ACTIONS_KEY)
    if not isinstance(fields, dict):
        return
    fields = {**fields, _POST_PROMPTS: _post_prompts(plan)}
    if fields.get("media_request") == "generate" and not getattr(plan, "image_prompt", None):
        fields["image_prompt"] = fallback_image_prompt(plan)
    state[PLAN_ACTIONS_KEY] = fields


def prompt_language(state: Any, plan: Any) -> str:
    """The language the planner wrote its image prompts in: the output_language
    this message sets (its quote this turn's words), else the payload's "Image prompt language"."""
    from app.agents.graph.pipeline.image_language import planned_language
    from app.agents.graph.pipeline.plan_language import language_quoted

    language = getattr(plan, "output_language", None)
    if language_quoted(state, language, getattr(plan, "output_language_quote", None)):
        return " ".join(str(language).split()).title()
    return planned_language(state)


def _subject_prompt(subject: str) -> str:
    subject = " ".join(str(subject or "").split())
    return f"An image for a social media post on this subject: {subject}" if subject else ""


def fallback_image_prompt(plan: Any) -> str:
    """An image prompt from the plan's own subject — the first post's angle, else its
    brief — when the planner gave none; never the post's opening words."""
    angles = [a for a in getattr(plan, "angles", None) or [] if isinstance(a, str) and a.strip()]
    return _subject_prompt(angles[0] if angles else str(getattr(plan, "brief", "") or ""))


def _created_posts(state: Any, summary: dict) -> list[dict]:
    """The posts this turn wrote, as staged for the post-run merge, in order."""
    if not summary.get("created"):
        return []
    ids = (state.get(PENDING_CREATED_KEY) or {}).get("post_ids") or []
    posts = [state.get(f"_pending_post:{pid}") for pid in ids]
    return [p for p in posts if isinstance(p, dict) and p.get("id")]


def _on_a_draft(state: Any, post: dict) -> bool:
    """The new post holds a calendar entry already: it took its target's over (``regeneration.carry_entries``)."""
    return bool((state.get(f"_pending_post:{post['id']}") or post).get("saved_draft_id"))


def kept_date_lines(state: Any, posts: list[dict], placement: dict) -> list[str]:
    """A day or free slots the user asked for new posts that stayed on their targets' saved drafts (``_place``
    leaves those as they are): said, never a date they believe changed."""
    from app.agents.graph.pipeline.turn_headline import board_number, merged_board

    if placement.get("kind") == "drafts" or placement.get("source") != "plan":
        return []
    board = merged_board(state)
    numbers = [board_number(board, p["id"]) for p in posts if _on_a_draft(state, p)]
    return [f"{f'Post {n}' if n else 'The new post'} kept its saved draft, and its date was not changed."
            for n in numbers]


def _place(user_id: str, state: Any, posts: list[dict], placement: dict, verify: Any = None) -> tuple[list[dict], dict, dict]:
    """(results, saved, account names) on one worker thread. A post holding a calendar
    entry already (a replacement that took its target's over) is never placed again; a time
    listed for it is its own, never the next post's."""
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.studio_placement import place
    from app.services.studio_plan import chat_connections, in_account_order, state_connection_ids

    free = [post for post in posts if not _on_a_draft(state, post)]
    if not free:
        return [], {}, {}
    if times := list(placement.get("times") or []):
        times += [None] * (len(posts) - len(times))  # a post past the times named still asks its own
        placement = {**placement, "times": [at for post, at in zip(posts, times) if post in free]}
    posts = free

    from app.agents.tools.in_progress import add_in_progress_action, set_acting
    from app.services.studio_placement import saved_marks

    session_id = str(state.get("_session_id") or "")
    set_acting(session_id, True)
    db = SessionLocal()
    try:
        user = db.get(User, uuid.UUID(str(user_id)))
        if user is None:
            return [], {}, {}
        # The reply names them in the accounts' own order, as the cards do.
        connections = in_account_order(db, user, chat_connections(db, user, state_connection_ids(state)))
        names = {str(c.id): c.platform for c in connections}
        results, saved = place(db, user, state, posts, placement, verify=verify)
        # A Stop leaves this thread running: what it placed is mirrored for the rescue.
        revisions = {str(p["id"]): p.get("updated_at") for p in posts}
        add_in_progress_action(session_id, {"results": results, "accounts": names, "marks": {
            pid: {**mark, "saved_revision": revisions.get(pid)} for pid, mark in saved_marks(results, saved).items()}})
        return results, saved, names
    finally:
        set_acting(session_id, False)
        db.close()


def named_for_placement(state: Any, posts: list[dict], fields: dict) -> list[dict]:
    """The new posts the placement is for: "Write 3 posts, and schedule
    post 1 for Thursday at 9:00" scheduled all three. Only the posts the planner names
    (``placement_posts``) when its quote is this turn's words and carries each of those numbers
    in digits (the numbers are checked, the words are the model's) — by their board
    number, else their place among this turn's new posts; else every new post, as before."""
    from app.agents.graph.pipeline.turn_headline import board_number, merged_board
    from app.agents.shared.turn_quotes import quote_numbers, words_in_order_this_turn

    named = [n for n in fields.get("placement_posts") or [] if isinstance(n, int)]
    quote = str(fields.get("placement_posts_quote") or "")
    if not named or not words_in_order_this_turn(state, quote) or not set(named) <= quote_numbers(quote):
        return posts
    board = merged_board(state)
    by_board = [p for p in posts if board_number(board, p["id"]) in named]
    if by_board:
        return by_board
    by_place = [p for n, p in enumerate(posts, 1) if n in named]
    return by_place or posts


def in_board_order(state: Any, posts: list[dict]) -> list[dict]:
    """The new posts in the order the board shows them once merged: a time per post
    (``placement_times``) goes to post 1, post 2, … as the user reads them."""
    from app.agents.graph.pipeline.turn_headline import board_number, merged_board

    board = merged_board(state)
    return sorted(posts, key=lambda p: board_number(board, p.get("id")) or len(board) + 1)


def number_placed(state: Any, results: list[dict]) -> None:
    """Stamp each result with its post's board number once this turn's posts merge
    (``board_n``), so the reply names it ("Scheduled post 2 for …", "Which time for
    post 5?") as the SCHEDULE branch's does."""
    from app.agents.graph.pipeline.turn_headline import board_number, merged_board

    board = merged_board(state)
    for result in results:
        n = board_number(board, result.get("session_post_id")) if result.get("session_post_id") else None
        if n:
            result["board_n"] = n


def placement_lines(state: Any, results: list[dict], pinned: Optional[dict] = None, in_drafts: int = 0) -> list[str]:
    """The reply's English lines for the placement's outcomes; a first day the user
    named (``params.from``) is said with the slots, or said unmet. Posts on different
    times are each named with theirs ("post 1 Mon Nov 23, 9:00; post 2 Tue …").

    ``pinned``: a Ukrainian reply's receipt lines (``result_line``'s own uk template, "…")
    go into it as ``[[PLACED_A]]``… slots finalize fills after translating,
    so the translator can never drop or merge one (a uk reply lost its scheduled line).

    ``in_drafts``: this turn's new posts already in drafts beside the ones placed here — a redo's
    replacement written onto its target's draft (``edit_drafts.write_saved_drafts``), never placed
    again: "redo it as 2 posts" said "Saved it" with both in drafts. Counted only with
    a draft the placement saved, so a 1→1 redo says no more than before."""
    from app.agents.graph.credit_refusals import merge_credit_refusals
    from app.agents.graph.pipeline.destination_account import said_no_account
    from app.agents.graph.schedule_finalize import _day, _when, merge_needs_time, reply_uk, result_line

    uk = reply_uk(state)  # every date in the reply's language: the English lines are translated, a date kept

    def since(r: dict, key: str = "from") -> str:
        day = (r.get("params") or {}).get(key)
        return _day(state, day, uk, year=True) if day else ""

    dated = [r for r in results if r.get("code") == "draft_saved" and r.get("at")]
    # A free slot the placement found (``params.slot``), else the time the user asked for.
    slotted = [r for r in dated if (r.get("params") or {}).get("slot")]
    asked = [r for r in dated if not (r.get("params") or {}).get("slot")]
    plain = [r for r in results if r.get("code") == "draft_saved" and not r.get("at")]
    lines: list[str] = []
    fixed: set[str] = set()  # lines whole in the reply's language (result_line's templates)
    for group, lead in ((slotted, "Placed {n} draft{s} in your free slots"), (asked, "Dated {n} draft{s} for the {t} you asked")):
        if not group:
            continue
        n = len(group)
        apart = len({r["at"] for r in group}) > 1
        when = "; ".join(dict.fromkeys(
            f"post {r['board_n']} {_when(state, r['at'], uk)}" if apart and r.get("board_n")
            else _when(state, r["at"], uk) for r in group
        ))
        lead = lead.replace("{t}", "times" if apart else "time")
        first, last = since(group[0]), since(group[0], "until")
        lines.append(
            f"{lead.format(n=n, s='s' if n != 1 else '')}{f' from {first}' if first else ''}"
            f"{f' to {last}' if first and last else ''}: {when}. "
            f"{'They are drafts' if n != 1 else 'It is a draft'} on your calendar — nothing is scheduled."
        )
    unslotted = sum(int((r.get("params") or {}).get("count") or 0) for r in results
                    if r.get("code") == "no_free_slot" or r.get("code") == "no_account" and since(r))
    if len(plain) > unslotted:  # "No free slot … saved to your drafts" says it for those
        n = len(plain) + max(0, in_drafts)
        lines.append(f"Saved {'them' if n != 1 else 'it'} to your drafts.")
    for r in merge_credit_refusals(merge_needs_time(results)):
        code = r.get("code")
        if code == "needs_account" and said_no_account(state) and r.get("at"):
            # The destination note said no account; the time asked for is kept.
            lines.append(f"Name the account and {'they are' if len(results) > 1 else 'it is'} scheduled for "
                         f"{_when(state, r['at'], uk)}, as you asked — or pick one in Edit & Schedule on the post's card.")
            continue
        if code == "draft_saved" or (code == "needs_account" and said_no_account(state)):
            continue  # a post on no account: the destination note above already says so (h)
        if code == "no_free_slot":
            n = int((r.get("params") or {}).get("count") or 1)
            first, last = since(r), since(r, "until")
            window = (f"from {first} to {last}" if last else f"from {first} within the 30 days I plan ahead") if first \
                else "in the next 30 days"
            lines.append(
                f"No free slot {window} for {n} of them — "
                f"{'they are' if n != 1 else 'it is'} saved to your drafts."
            )
            continue
        if code == "no_account" and since(r):  # the period they named, said kept for later
            first, last, many = since(r), since(r, "until"), int((r.get("params") or {}).get("count") or 1) > 1
            lines.append(f"{result_line(state, r, uk)} {'They are' if many else 'It is'} saved to your drafts "
                         f"undated — once an account is chosen, ask me to place {'them' if many else 'it'} "
                         f"from {first}{f' to {last}' if last else ''}.")
            continue
        if code == "too_far" and r.get("op") == "place":
            first = since(r)
            lines.append(
                f"{first or 'That day'} is more than 30 days ahead — I schedule up to 30 days out, so "
                "nothing is scheduled; schedule them closer to the time."
            )
            continue
        lines.append(result_line(state, r, uk))
        fixed.add(lines[-1])
    lines = list(dict.fromkeys(line for line in lines if line))
    if pinned is None or not uk:
        return lines
    for i, line in enumerate(lines):
        if line in fixed:
            n, name = len(pinned) + 1, ""
            while n:  # A … Z, AA …: the slot pattern takes letters only
                n, r = divmod(n - 1, 26)
                name = chr(65 + r) + name
            pinned[f"[[PLACED_{name}]]"], lines[i] = line, f"[[PLACED_{name}]]"
    return lines


def dropped_placement_lines(fields: dict, placement: Optional[dict], n: int) -> list[str]:
    """The planner read a placement whose asking words were not the user's (``studio_placement.resolve``
    dropped it): say so, never a silent unscheduled post the user believes scheduled."""
    kind = fields.get("placement")
    if not kind or (placement or {}).get("source") == "plan":
        return []
    it, they = ("They are", "them") if n > 1 else ("It is", "it")
    if kind in ("schedule_at", "schedule_free_slots"):
        return [f"{it} on the board, not scheduled yet. Tell me when to post {they} — "
                f"\"schedule {they} tomorrow at 9\" or \"publish {they} now\"."]
    return [f"{it} on the board, not in your calendar yet. Say \"put {they} in my free slots\" "
            "or name a time."]


def planned_aspect(state: Any, aspect: Optional[str]) -> Optional[str]:
    """A create or edit plan's ``image_aspect`` for its cards — None when the user picked a
    shape in their image settings (``image_offer_card.shape_picked``: the composer's
    ``aspect_picked``, so a picked square holds too — R2-12): that pick stays
    theirs; an unpicked default takes the plan's."""
    from app.agents.graph.pipeline.image_offer_card import chosen_defaults, shape_picked

    from app.agents.action_settings import action_image
    from app.agents.generation_turn import field_image

    if not shape_picked(chosen_defaults(state)):
        return aspect
    if action_image(state).get("aspect") or field_image(state).get("aspect"):
        return None  # a shape the words or the request's field name stays theirs
    # A character or location sheet is a reference, never the post's picture: its layout needs its own shape, so
    # the image settings' shape yields to it (a 4:5 pick drew a character sheet as two short rows).
    return sheet_shape(state)


def sheet_shape(state: Any) -> Optional[str]:
    """The fixed shape of the Create character / Create location sheet this turn draws (16:9), else None."""
    from app.agents.shared.turn_skills import IMAGE_KINDS, active_skills
    from app.services.skill_defaults import SHEET_CATEGORIES, aspect_of

    return next((aspect_of(s["slug"]) for s in active_skills(state, IMAGE_KINDS)
                 if s.get("slug") in SHEET_CATEGORIES), None)


def image_cards(posts: list[dict], fields: dict, references: Optional[list[dict]] = None,
                state: Any = None) -> tuple[list[dict], list[str]]:
    """The pictures to draw on the new posts and the line for those left out
    (``image_offer_card``: the turn's chosen model, else the default, and the most each
    charges, with ``references`` the with-photos price and the photo's shape). One per
    ``image_prompts`` sentence, else the one ``image_prompt``; with ``image_each_post``
    one for each post in order (at least one per post), else all on the first. Their shape:
    the user's kept image setting, else the plan's ``image_aspect`` (the words, else the
    turn's image skills — :func:`planned_aspect`)."""
    from app.agents.graph.pipeline.image_draw import MAX_DRAWS, left_out_line

    if not posts:
        return [], []
    each = bool(fields.get("image_each_post")) and len(posts) > 1
    prompts = [p for p in fields.get("image_prompts") or [] if isinstance(p, str) and p.strip()]
    asked = max(len(prompts), len(posts) if each else 1)
    own = list(fields.get(_POST_PROMPTS) or [])
    from app.agents.shared.turn_quotes import exact_span_this_turn

    # The user's own prompt, sent as is when they ask: a span of their message, character for character.
    verbatim = exact_span_this_turn(state, fields.get("image_prompt_verbatim")) if state is not None else None
    cards, lines = [], []
    queued: dict[str, int] = {}
    for i in range(min(asked, MAX_DRAWS)):
        post = posts[i % len(posts)] if each else posts[0]
        prompt = verbatim or ((prompts[i] if i < len(prompts) else "") or (own[i % len(posts)] if each and i % len(posts) < len(own)
                  else "") or fields.get("image_prompt") or str(post.get("post") or ""))
        # Room on the post before a paid draw (the chat photos it just got count): a one-image
        # network's photo is replaced, a full post refused.
        replace_id, line, refused = room_on(state, post, None, queued.get(str(post["id"]), 0))
        lines += [line] if line else []
        if refused:
            continue
        card = build_card(prompt, post, references, aspect=planned_aspect(state, fields.get("image_aspect")),
                          state=state, replace_media_id=replace_id, verbatim=bool(verbatim),
                          prompt_language=fields.get(_PROMPT_LANGUAGE))
        if card is not None:
            cards.append(card)
            queued[str(post["id"])] = queued.get(str(post["id"]), 0) + (0 if replace_id else 1)
    return cards, list(dict.fromkeys([*lines, *[line for line in [left_out_line(asked)] if line]]))


def _mark_saved(state: Any, posts: list[dict], results: list[dict], saved: dict[str, str]) -> None:
    """The staged posts saved this turn remember their draft (a later save reuses it)
    and the date the placement set on it (``studio_placement.saved_marks``)."""
    from app.services.studio_placement import saved_marks

    marks = saved_marks(results, saved)
    for post in posts:
        mark = marks.get(str(post["id"]))
        if mark:
            state[f"_pending_post:{post['id']}"] = {**post, **mark, "saved_revision": post.get("updated_at")}


async def create_place_node(ctx: Context, node_input: Any):
    """Place the new posts and queue the image they asked for; the summary goes on."""
    from app.agents.graph.manage_finalize import _coerce_summary
    from app.agents.graph.pipeline.destination_account import destination_notes
    from app.agents.graph.pipeline.edit_drafts import write_saved_drafts
    from app.agents.graph.pipeline.carousel_draw import deck_posts, queue_deck, slide_tier_line
    from app.agents.graph.pipeline.image_draw import queue
    from app.agents.graph.pipeline.post_photos import attach_create_photos
    from app.agents.graph.schedule_finalize import log_cards
    from app.services.studio_placement import TO_SCHEDULE, resolve

    state = ctx.state
    summary = dict(_coerce_summary(node_input))
    fields = state.get(PLAN_ACTIONS_KEY) or {}
    state[PLAN_ACTIONS_KEY] = None
    posts = _created_posts(state, summary)
    if not posts:
        return Event(output=_noted(summary, destination_notes(state, summary.get("created") or 0)))
    results: list[dict] = []
    cards: list[dict] = []
    posts, notes = await attach_create_photos(state, posts, fields)
    # A replacement that took over its target's calendar entry (regeneration.carry_entries)
    # is written onto that draft, same time and status; ``_place`` skips it.
    rewritten: list[str] = []  # the new posts now on their targets' undated drafts
    notes += await write_saved_drafts(state, rewritten)
    later = bool(state.get(PLACE_LATER_KEY))
    placement = None if later else resolve(state, fields)
    if fields.get("placement_where") or fields.get("placement_schedule"):
        logger.info("[STUDIO] plan placement where=%s schedule=%s from=%s until=%s -> %s, resolved %s",
                    fields.get("placement_where"), fields.get("placement_schedule"), fields.get("placement_from"),
                    fields.get("placement_until"), fields.get("placement"), (placement or {}).get("kind"))
    notes += [] if later else dropped_placement_lines(fields, placement, len(posts))
    user_id = state.get("_user_id")
    # A carousel's slides go on before it is placed: ``create_draw`` places it.
    decks = deck_posts(state, posts)
    deck_ids = {str(p["id"]) for p in decks}
    if placement and user_id:
        named = named_for_placement(state, in_board_order(state, posts), fields)
        targets = [p for p in named if str(p["id"]) not in deck_ids]
        if targets:
            notes += kept_date_lines(state, targets, placement)
            in_drafts = sum(1 for p in targets if str(p["id"]) in set(map(str, rewritten)))
            results, more, more_cards = await run_placement(state, posts, targets, fields, placement, summary,
                                                            in_drafts=in_drafts)
            notes += more
            cards += more_cards
        decks = [p for p in decks if p in named]
    for deck in decks[:1]:
        notes += queue_deck(state, deck, fields, placement)
        notes += [line for line in [slide_tier_line(state, deck)] if line]
    remember_account_ask(state, results)  # placed or not: a post on no account asks which
    draws = fields.get("media_request") == "generate" and image_asked(state, fields)
    if draws and (undrawn := undrawn_tier_line(state)):
        notes.append(undrawn)  # a resolution the words name that its model does not draw
    elif draws:
        # The image's own photos (PostPlan.image_photos), never the ones only put on the post; and the
        # ones it follows as an example of style and format (image_example_photos).
        refs, lines = chat_photo_refs(state, list(fields.get("image_photos") or []))
        examples, more = chat_photo_refs(state, list(fields.get("image_example_photos") or []))
        lines += more
        refs, more = capped(without_copies(state, [*refs, *as_examples(examples)]))
        notes += lines + more
        await post_media.load(state, posts)  # the chat photos just put on them count against their room
        # In a thread: a card's room reads its draft.
        images, left_out = await asyncio.to_thread(image_cards, posts, fields, refs, state)
        queue(state, images)
        notes += left_out
    log_cards(state, cards)
    # The pick's line ("Written for … — when you schedule, it goes to each") says no
    # "when you schedule" for posts this placement scheduled.
    placed = {str(r.get("session_post_id")) for r in results if r.get("code") in ("scheduled", "queued", TO_SCHEDULE)}
    from app.agents.graph.pipeline.schedule_undo import record_scheduled

    for result in results:
        record_scheduled(state, result)  # the new posts' deliveries: "undo" cancels them with the posts
    scheduled = later or (bool(placed) and {str(p["id"]) for p in posts} <= placed)
    return Event(output=_noted(summary, destination_notes(state, summary.get("created") or 0, scheduled) + notes))


async def run_placement(state: Any, posts: list[dict], targets: list[dict], fields: dict, placement: dict,
                        summary: dict, verify: Any = None, in_drafts: int = 0) -> tuple[list[dict], list[str], list[dict]]:
    """Place ``targets`` (of this turn's ``posts``): ``(results, the reply's lines, receipt
    cards)``; the posts saved remember their drafts; ``summary`` takes the pinned lines.
    ``verify``: ``studio_placement.place``'s check of each saved draft (a carousel's).
    ``in_drafts``: the targets already on an undated draft (:func:`placement_lines`)."""
    from app.agents.generation_turn import warn
    from app.agents.graph.agent_v2.generation_placing import hold, note_results
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY
    from app.agents.graph.schedule_finalize import build_cards
    from app.services.generation_schedule import SCHEDULE_NOT_ALLOWED
    from app.services.studio_placement import TO_SCHEDULE, drafts_only_kind

    user_id = state.get("_user_id")
    results, saved, names = await asyncio.to_thread(_place, user_id, state, targets, placement, verify)
    state[SCHEDULE_ACCOUNTS_KEY] = names
    number_placed(state, results)
    _mark_saved(state, posts, results, saved)
    pinned: dict[str, str] = {}
    note_results(state, results)
    if drafts_only_kind(state, placement) != placement.get("kind"):
        warn(state, SCHEDULE_NOT_ALLOWED, "schedule", words=str(placement.get("kind")))
    hold(state, results)
    # Said by the carousel's own line, and once a generation's posts are scheduled.
    shown = [r for r in results if r.get("code") not in ("save_incomplete", TO_SCHEDULE)]
    lines = placement_lines(state, shown, pinned, in_drafts)
    summary["verbatim"] = {**(summary.get("verbatim") or {}), **pinned}
    return results, lines, build_cards(state, shown)


def image_asked(state: Any, fields: dict) -> bool:
    """A draw costs credits, and a skill never asks for one: in a turn
    with skills applied, ``media_request == "generate"`` queues a draw only when its
    ``image_quote`` is this turn's own words (the ``image_first`` check), else nothing is
    drawn. A turn with no skills keeps the planner's read as it was; a ``generate_post``
    request's own image needs no words."""
    from app.agents.generation_turn import asks_image
    from app.agents.shared.turn_skills import active_skills
    from app.agents.shared.turn_quotes import words_in_order_this_turn

    if asks_image(state) or not active_skills(state):
        return True
    quote = fields.get("image_quote")
    if isinstance(quote, str) and words_in_order_this_turn(state, quote):
        return True
    logger.info("[STUDIO] create: generate with skills applied and no image ask of this turn's (%r) — not drawn",
                quote)
    return False


def _noted(summary: dict, notes: list[str]) -> dict:
    if notes:
        summary["notes"] = [*(summary.get("notes") or []), *notes]
    return summary


__all__ = [
    "OFFER_PROMPT_CHARS",
    "PLACE_LATER_KEY",
    "PLAN_ACTIONS_KEY",
    "create_place_node",
    "dropped_placement_lines",
    "fallback_image_prompt",
    "image_cards",
    "number_placed",
    "placement_lines",
    "remember_plan_actions",
]
