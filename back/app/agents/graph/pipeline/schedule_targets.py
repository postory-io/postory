"""Which post a SCHEDULE turn means: the facts its planner reads and its "which one?".

"post 2" in a Studio chat is the board's (the Posts tab's) second post, for every
schedule action. The planner saw the board and a separately numbered CALENDAR (the
account's whole next days, other chats' posts too), so "cancel post 2" on a
queued post read as calendar item 2 — a dated draft — and answered "That post
isn't scheduled". So the planner now sees, per board post, where it stands on the
calendar, each calendar item that IS a board post marked with its board number,
and the post the last turn acted on ("move it to Friday"). All from structured
facts — ids, the calendar rows, the board's ``placement`` — never words.

When the words fit several posts ("cancel the scheduled one" with two scheduled),
the planner names them (``SchedulePlan.candidates``, board numbers) and the reply
asks "which one: post 1 or post 3?" with only the numbers the board has.
"""

from __future__ import annotations

from typing import Any, Optional

from app.agents.graph.pipeline.last_created import last_acted_ids
from app.agents.graph.reply_language import quoted

#: The calendar posts (post ids) the last SCHEDULE turn or archive click acted on: the next turn's
#: list holds them whatever their state ("restore it" right after an archive).
LAST_ACTED_POSTS_KEY = "_last_acted_posts"


def remember_acted_posts(state: Any, results: list[dict]) -> None:
    """Keep the posts this turn's results acted on or offered (their ids, never words), for the
    next turn's list; a turn that acted on none keeps the last ones."""
    ids = [str(r["post_id"]) for r in results if r.get("post_id") and (r.get("ok") or r.get("code") in (
        "went_out", "in_archive", "published_stays", "already_archived"))]
    if ids:
        state[LAST_ACTED_POSTS_KEY] = list(dict.fromkeys(ids))[:10]


def name_acted_posts(state: Any, results: list[dict]) -> None:
    """Each done result's post by its start (``params.preview``), from its board card or its list
    line: the reply's receipt shows the acted-on post as a compact card."""
    from app.agents.graph.pipeline.archive_offer import _preview
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY

    board = [p for p in state.get("posts") or [] if isinstance(p, dict)]
    listing = [i for i in state.get(SCHEDULE_LIST_KEY) or [] if isinstance(i, dict)]
    for r in results:
        if not r.get("ok") or (r.get("params") or {}).get("preview"):
            continue
        spid, pid = str(r.get("session_post_id") or ""), str(r.get("post_id") or "")
        card = next((p for p in board if spid and str(p.get("id")) == spid
                     or pid and str(p.get("saved_draft_id") or "") == pid), None)
        if card is not None:
            text = _preview((card.get("parts") or [None])[0] or card.get("post"))
        else:
            text = next((_preview(i.get("preview")) for i in listing if pid and str(i.get("post_id")) == pid), "")
        if text:
            r["params"] = {**(r.get("params") or {}), "preview": text}


def board_refs(state: Any) -> dict[str, int]:
    """``{saved draft id: board number}`` — a calendar item that is a board post."""
    refs: dict[str, int] = {}
    for n, post in enumerate(state.get("posts") or [], 1):
        draft_id = post.get("saved_draft_id") if isinstance(post, dict) else None
        if draft_id:
            refs.setdefault(str(draft_id), n)
    return refs


def archived_card_posts(state: Any) -> dict[str, tuple[str, int]]:
    """``{post id: (card id, board number)}`` — the calendar posts this chat's archived cards stand for (a
    card archived with its publish queued: its saved draft and the posts whose deliveries that archive
    cancelled, ``cancelled_delivery_post_ids``), each with the board number the card had (``restore_index``
    + 1, ``post_restore_order.remember_restore_position``). A card with no kept place gives none."""
    out: dict[str, tuple[str, int]] = {}
    for card in state.get("archived_posts") or []:
        index = card.get("restore_index") if isinstance(card, dict) else None
        if not isinstance(index, int) or index < 0 or card.get("original_post_id"):
            continue
        for post_id in [card.get("saved_draft_id"), *(card.get("cancelled_delivery_post_ids") or [])]:
            if post_id:
                out.setdefault(str(post_id), (str(card.get("id")), index + 1))
    return out


def mark_archived_board_numbers(state: Any, listing: list[dict]) -> list[dict]:
    """``listing`` with each archived calendar line of a post an archived card stands for
    (:func:`archived_card_posts`) marked ``was_board_n``: "restore post 2" names the card that was board
    post 2 though its line is the calendar's. One line per post and per card — the first
    listed; an ARCHIVED IN THIS CHAT line keeps its own (``schedule_more_ops.chat_archive_items``)."""
    from app.agents.graph.pipeline.schedule_more_ops import CHAT_ARCHIVED

    cards = archived_card_posts(state)
    seen: set[str] = set()
    out = []
    for item in listing:
        if not item.get(CHAT_ARCHIVED):
            item = {k: v for k, v in item.items() if k != "was_board_n"}
            card = cards.get(str(item.get("post_id") or "")) if item.get("kind") == "archived" else None
            if card is not None and not {str(item["post_id"]), card[0]} & seen:
                seen |= {str(item["post_id"]), card[0]}
                item["was_board_n"] = card[1]
        out.append(item)
    return out


def _standing(post: dict, listing: list[dict], accounts: dict[str, str], zone=None) -> str:
    """Where one board post stands: its calendar rows (local times), else its card's placement."""
    from datetime import timezone

    draft_id = str(post.get("saved_draft_id") or "")
    rows = [(n, item) for n, item in enumerate(listing, 1) if draft_id and item.get("post_id") == draft_id]
    scheduled = [(n, item) for n, item in rows if item.get("kind") == "scheduled"]
    if any(item.get("status") == "publishing" for _n, item in scheduled):
        return "PUBLISHING now"
    failed = [(n, item) for n, item in scheduled if item.get("status") == "failed"]
    scheduled = [(n, item) for n, item in scheduled if item.get("status") != "failed"]

    def times(found) -> str:
        return ", ".join(f"{local_label(item['at'], zone or timezone.utc)} on "
                         f"{', '.join(accounts.get(c, '?') for c in item.get('connection_ids') or [item.get('connection_id') or ''])}"
                         f" (CALENDAR [{n}])" for n, item in found)

    if failed and not scheduled:
        return f"FAILED to publish: {times(failed)} — a retry re-arms it"
    if scheduled:
        return f"SCHEDULED (queued or timed): {times(scheduled)}"
    if rows and rows[0][1].get("undated"):
        return f"saved draft, no date (CALENDAR [{rows[0][0]}], the Drafts tab) — not scheduled"
    if rows:
        n, item = rows[0]
        return f"DATED DRAFT {local_label(item['at'], zone or timezone.utc)} (CALENDAR [{n}]) — not scheduled"
    placement = post.get("placement") if isinstance(post.get("placement"), dict) else {}
    state = placement.get("state")
    if state in ("scheduled", "queued"):
        return f"SCHEDULED (queued or timed): {placement.get('at') or 'later than the calendar shows'}"
    if state == "publishing":
        return "PUBLISHING now"
    if draft_id or state == "draft_saved":
        return "saved draft — not scheduled"
    return "not saved yet — not scheduled"


def _card_lines(facts: dict, accounts: dict[str, str], zone) -> list[str]:
    """A board post's card as the planner reads it (``card_issues.card_facts``): each ticked
    account — its handle, main, own or shared text, non-default settings, lock — then its issues by code."""
    def name(cid: Any) -> str:
        return accounts.get(str(cid), "?").split(" (")[0]

    ticked = []
    for a in facts.get("accounts") or []:
        bits = (["main"] if a.get("primary") else []) + [f"{a.get('text')} text"]
        bits += [f"{k}={v}" for k, v in (a.get("settings") or {}).items()]
        if a.get("lock"):
            bits.append(f"{a['lock']} {local_label(a['at'], zone)}" if a.get("at") and a["lock"] == "queued"
                        else str(a["lock"]))
        elif a.get("failed"):
            bits.append("FAILED")
        ticked.append(f"{name(a.get('id'))} ({', '.join(bits)})")
    issues = [f"{name(i.get('account_id')) if i.get('account_id') else 'card'}: {i.get('code')} ({i.get('kind')})"
              for i in facts.get("issues") or []]
    return [f"  card accounts: {'; '.join(ticked) or 'none'}",
            f"  card issues: {'; '.join(issues) or 'none — it can go out'}"]


def board_standing_block(state: Any, listing: list[dict], accounts: dict[str, str],
                         facts: Optional[list[dict]] = None) -> str:
    """The planner's "BOARD ON THE CALENDAR" lines: each board post's number, its
    standing, [SELECTED] and [LAST ACTED] (the post(s) the last turn acted on); with ``facts``
    (``card_issues.card_facts``, board order) its card's accounts and issues under it."""
    posts = [p for p in state.get("posts") or [] if isinstance(p, dict)]
    if not posts:
        return "No posts on the board."
    from app.agents.graph.pipeline.schedule_ops import chat_zone

    selected, zone = state.get("selected_post_id"), chat_zone(state)
    acted = set(last_acted_ids(state))
    lines = []
    for n, post in enumerate(posts, 1):
        marks = ""
        if selected and post.get("id") == selected:
            marks += " [SELECTED]"
        if str(post.get("id")) in acted:
            marks += " [LAST ACTED]"
        lines.append(f"post {n} id={post.get('id')}{marks}: {_standing(post, listing, accounts, zone)}")
        if facts and n <= len(facts) and facts[n - 1]:
            lines += _card_lines(facts[n - 1], accounts, zone)
    return "\n".join(lines)


def last_acted_post(state: Any) -> Optional[dict]:
    """The one board post the last turn acted on, else None (none, or several)."""
    ids = last_acted_ids(state)
    if len(ids) != 1:
        return None
    return next((p for p in state.get("posts") or [] if str(p.get("id")) == ids[0]), None)


def board_candidates(state: Any, candidates: list[int]) -> list[int]:
    """The planner's candidate numbers that are real board posts, in order, once."""
    size = len(state.get("posts") or [])
    return list(dict.fromkeys(n for n in candidates if 1 <= n <= size))


def _board_number(state: Any, result: dict) -> Optional[int]:
    """The board number of the post ``result`` names — by ``session_post_id`` (a board
    op) or by the draft a calendar op touched — else None (a calendar post off the board)."""
    posts = list(state.get("posts") or [])
    session_post_id = str(result.get("session_post_id") or "")
    for n, post in enumerate(posts, 1):
        if session_post_id and isinstance(post, dict) and str(post.get("id")) == session_post_id:
            return n
    return board_refs(state).get(str(result.get("post_id") or ""))


def acted_board_ids(state: Any, results: list[dict]) -> list[str]:
    """The board posts this turn's results name, ok or refused alike: "tomorrow at 9"
    right after "schedule post 2 → which time?" still means post 2."""
    posts = list(state.get("posts") or [])
    numbers = [_board_number(state, result) for result in results]
    return list(dict.fromkeys(str(posts[n - 1].get("id")) for n in numbers if n is not None))


def number_results(state: Any, results: list[dict]) -> None:
    """Stamp each result with its post's board number (``board_n``), so the reply names
    the post ("Cancelled post 2 — …"). Read before ``settle_board`` moves an archived
    post off the board and renumbers the rest."""
    for result in results:
        n = _board_number(state, result)
        if n is not None:
            result["board_n"] = n


#: A delivery's calendar word by its status (``studio_plan.calendar_items``).
_KIND_WORDS = {"publishing": "PUBLISHING NOW", "failed": "FAILED"}


def local_label(value: str, zone, date: bool = False) -> str:
    """"Mon Nov 24, 10:00" — a calendar item's time in the user's zone: the planner reads
    "my Monday post" off it (was a UTC ISO time it never matched to a weekday);
    with ``date``, its local "2026-11-24"."""
    from datetime import datetime

    try:
        at = datetime.fromisoformat(str(value)).astimezone(zone)
    except (TypeError, ValueError):
        return str(value or "")
    return at.date().isoformat() if date else f"{at:%a %b} {at.day}, {at:%H:%M}"


#: A FOUND post's word by its kind (``services/post_finder``).
_FOUND_WORDS = {"published": "PUBLISHED (already went out — still plan the action the user asked on it, restore too; "
                              "code answers when and where it went out)",
                "archived": "ARCHIVED (in the user's Archive; restore brings it back as a draft)"}


def _item_word(item: dict) -> str:
    from app.agents.graph.pipeline.schedule_more_ops import CHAT_ARCHIVED

    if item.get(CHAT_ARCHIVED):
        return "ARCHIVED IN THIS CHAT (removed from this chat's posts; restore puts it back)"
    if item.get("kind") in _FOUND_WORDS:
        return _FOUND_WORDS[item["kind"]]
    if item.get("undated"):
        return "UNSCHEDULED DRAFT"
    word = _KIND_WORDS.get(item.get("status"), "SCHEDULED") if item["kind"] == "scheduled" else "DRAFT"
    return word + (" (reminder)" if item.get("mode") == "reminder" else "")


def _calendar_block(listing: list[dict], accounts: dict[str, str], refs: Optional[dict[str, int]] = None,
                    zone=None) -> str:
    """The numbered calendar, one line per post and time (``studio_plan.by_post``) at its local
    weekday, date and time; an item that is a board post says which (``board_refs``). FOUND lines (a
    search, ``schedule.run_search``) and the posts the last turn acted on follow, any date or state."""
    from datetime import timezone

    from app.services.studio_plan import CONTEXT_DAYS

    from app.agents.graph.pipeline.schedule_more_ops import CHAT_ARCHIVED

    own = [i for i in listing if not (i.get("found") or i.get("last_acted") or i.get(CHAT_ARCHIVED))]
    if not listing:
        return (f"Nothing scheduled, failed or dated in the next {CONTEXT_DAYS} days.\n"
                "No UNSCHEDULED DRAFT: the user's Drafts tab holds no draft.")
    refs = refs or {}
    lines = [f"Every post of the user's accounts in the next {CONTEXT_DAYS} days (and the last week's failed ones), "
             "soonest first, in the user's local time (other chats' too); then the user's UNSCHEDULED DRAFTS "
             "(their Drafts tab: saved, no date, not scheduled), most recent first; then FOUND posts (a search, any "
             "date and state), the posts the last turn acted on ([LAST ACTED]) and the posts removed from this "
             "chat (ARCHIVED IN THIS CHAT):"]
    if not own:
        lines.append(f"(Nothing scheduled, failed or dated in the next {CONTEXT_DAYS} days.)")
    for n, item in enumerate(listing, 1):
        board = f" = board post {refs[item['post_id']]}" if item.get("post_id") in refs else ""
        if item.get("kind") == "archived" and item.get("was_board_n"):
            board = f" (was board post {item['was_board_n']})"
        on = ", ".join(accounts.get(c, "?") for c in item.get("connection_ids") or [item.get("connection_id") or ""]
                       if c) or "no account"
        found = ("FOUND " if item.get("found") else "") + ("[LAST ACTED] " if item.get("last_acted") else "")
        when = f"{local_label(item['at'], zone or timezone.utc)} " if item.get("at") else ""
        # A draft with no words and no file (``studio_plan._blank``): nothing a schedule can send.
        blank = " EMPTY (no text, no media — nothing to schedule)" if item.get("blank") else ""
        if not found and item.get("undated"):
            lines.append(f"[{n}] UNSCHEDULED DRAFT{blank} on {on} post_id={item['post_id']}{board}: "
                         f"{item.get('preview') or ''}")
            continue
        lines.append(f"[{n}] {found}{when}{_item_word(item)}{blank} on {on} post_id={item['post_id']}{board}: "
                     f"{item.get('preview') or ''}")
    if not any(item.get("undated") for item in own):
        lines.append("No UNSCHEDULED DRAFT: the user's Drafts tab holds no draft.")
    return "\n".join(lines)


def calendar_choices(state: Any, numbers: list[int]) -> list[str]:
    """'Mon Nov 24, 10:00 on X, Bluesky — "Coffee rituals that…"' for each CALENDAR [n] the
    planner found a day could mean (``SchedulePlan.calendar_candidates``): the "which one?"
    reply lists them, from the turn's calendar rows ("open my Monday post" with 14
    on Monday found nothing)."""
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY, SCHEDULE_LIST_KEY, chat_zone
    from app.agents.graph.schedule_finalize import _when, reply_uk  # finalize imports this module
    from app.agents.shared.networks import provider_of

    # A Ukrainian reply's dates in Ukrainian (``_when``) and " · " for "on".
    uk = reply_uk(state)
    listing = list(state.get(SCHEDULE_LIST_KEY) or [])
    names = dict(state.get(SCHEDULE_ACCOUNTS_KEY) or {})
    out = []
    for n in dict.fromkeys(numbers):
        if not 1 <= n <= len(listing):
            continue
        item = listing[n - 1]
        ids = sorted(item.get("connection_ids") or [], key=lambda c: list(names).index(c) if c in names else len(names))
        nets = [getattr(provider_of(names.get(c) or ""), "network_name", "") for c in ids]
        on = ", ".join(dict.fromkeys(x for x in nets if x))
        preview = " ".join(str(item.get("preview") or "").split())[:60]
        when = _choice_when(item, chat_zone(state), _when(state, item.get("at"), True) if uk else "")
        quote = f" — {quoted(preview + '…')}" if preview else ""
        out.append(f"{when}{(f' · {on}' if uk else f' on {on}') if on else ''}{quote}")
    return out


def _choice_when(item: dict, zone, at: str = "") -> str:
    """"Mon Nov 24, 10:00" (``at``: the time as given) · "Published Mon Nov 3, 10:00" · "Archived" · "Draft, no date"."""
    at = at or (local_label(item["at"], zone) if item.get("at") else "")
    if item.get("kind") == "published":
        return f"Published {at}".strip()
    if item.get("kind") == "archived":
        return f"Archived{f' (dated {at})' if at else ''}"
    return at or "Draft, no date"


#: Calendar ops a day alone may not pick one post for (``day_choices``): a card's setup and its reads too
#: ("set the topic on my Friday post" with two on Friday asks which).
_DAY_PICKED_OPS = ("open", "move", "retry", "cancel", "delete", "duplicate", "publish_now", "set_accounts",
                   "use_shared_text", "set_settings", "show_issues", "explain_failure")
#: Which of a day's posts a cancel or a retry can act on, when the day holds any such post (a cancel's
#: "which one?" listed the day's drafts it had cancelled beside the one post still scheduled).
DAY_KIND = {"cancel": lambda i: i.get("kind") == "scheduled" and i.get("status") != "failed",
            "retry": lambda i: i.get("status") == "failed"}


def of_kind(action: str, listing: list, numbers: list[int]) -> list[int]:
    """``numbers`` (CALENDAR [n]) a cancel or retry can act on (:data:`DAY_KIND`), when any; else all of them."""
    kind = DAY_KIND.get(action)
    return ([n for n in numbers if kind(listing[n - 1])] or numbers) if kind else numbers


def day_choices(state: Any, ops: list) -> list[str]:
    """The "which one?" choices when a calendar op names its post by a day alone (``ref_date``, no
    ``ref_time``) and that local day holds two or more posts (on the op's accounts, when it names
    any; a cancel's scheduled ones and a retry's failed ones when it holds any: :func:`of_kind`): the planner then picked one of them for the user — "open my Tuesday post" opened the
    10:00 one of two. From the plan's fields and the turn's calendar rows, never words.
    Words of the user's that single one out (``pick_quote``: "the last one", "…") let the planner's
    position stand when it is one of that day's posts — words of this message or of the request it answers, never an
    earlier message's ("cancel my Friday post" sent again after "the 09:00 one"). A post named by "it",
    a number or "all" beside its day is named: nothing to ask."""
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY, chat_zone
    from app.agents.graph.pipeline.archived_refs import resolve_position
    from app.agents.shared.turn_quotes import words_in_order_this_turn

    listing = list(state.get(SCHEDULE_LIST_KEY) or [])
    for op in ops:
        if op.list != "calendar" or op.action not in _DAY_PICKED_OPS or not op.ref_date or op.ref_time \
                or op.named_by in ("all", "it", "number"):  # "cancel both my Friday posts", "cancel it": named
            continue
        found = [n for n, item in enumerate(listing, 1) if item.get("at")
                 and local_label(item["at"], chat_zone(state), date=True)
                 == op.ref_date and (not op.connection_ids or set(op.connection_ids) & set(item.get("connection_ids")
                                                                                          or [item.get("connection_id")]))]
        found = of_kind(op.action, listing, found)
        if len({listing[n - 1].get("post_id") for n in found}) <= 1:
            continue
        index = resolve_position(op.position, len(listing)) if op.position is not None else None
        picked = index + 1 if index is not None else None
        if (picked in found and op.pick_quote
                and words_in_order_this_turn(state, op.pick_quote, asked_ok=True)):
            continue  # "the last one" of that day: the user's pick, the planner's position stands
        return calendar_choices(state, found)
    return []


#: Ops that act on no post (``schedule_ops._Run.run``).
_NO_POST_OPS = ("show_calendar", "show_slots", "delete_forever")
#: Ops on a post already on the calendar: its unnamed post is one of the scheduled ones.
_ON_SCHEDULED_OPS = ("move", "cancel", "retry")
#: Most posts an unnamed post's "which one?" lists.
UNNAMED_CHOICES = 8


def unnamed_post(state: Any, plan: Any) -> Optional[Any]:
    """A plan whose op names no post and nothing resolves it (no selection, no one board post, no
    last acted: ``schedule_ops.resolve_target``) — "move the post to Saturday 14:00" with two on the
    calendar ran as ``unknown_post`` and dead-ended. The plan becomes that op on the one
    calendar post that could be it (the planner's ``calendar_candidates``, else the upcoming posts
    on the op's accounts: scheduled ones for a move, cancel or retry); with several, ``needs_post``
    listing them (code asks, and the request is remembered so the answer completes it at its time).
    None when every op names or resolves its post."""
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY, resolve_target

    lost = [op for op in plan.operations if op.action not in _NO_POST_OPS and op.position is None
            and not op.post_id and resolve_target(state, op) is None]
    if not lost:
        return None
    op, listing = lost[0], list(state.get(SCHEDULE_LIST_KEY) or [])
    numbers = [n for n in plan.calendar_candidates if 1 <= n <= len(listing)]
    if not numbers and not plan.candidates:
        named = {str(c) for c in op.connection_ids}
        kinds = ("scheduled",) if op.action in _ON_SCHEDULED_OPS else ("scheduled", "draft")
        numbers = [n for n, item in enumerate(listing, 1) if item.get("kind") in kinds
                   and item.get("status") != "failed" and not item.get("last_acted") and not item.get("blank")
                   and (not named or named & {str(c) for c in item.get("connection_ids") or [item.get("connection_id")]})]
        numbers = numbers[:UNNAMED_CHOICES]
    if len(numbers) == 1 and len(plan.operations) == 1 and not plan.candidates:
        return plan.model_copy(update={"operations": [op.model_copy(update={"list": "calendar", "position": numbers[0]})],
                                       "error_code": "", "error": ""})
    return plan.model_copy(update={"operations": [], "error_code": "needs_post", "error": "",
                                   "calendar_candidates": numbers})


def which_one_line(numbers: list[int], uk: bool) -> str:
    """"Which one: post 1 or post 3?" for two or more board numbers, else ''."""
    if len(numbers) < 2:
        return ""
    word, joiner = ("пост", "чи") if uk else ("post", "or")
    named = [f"{word} {n}" for n in numbers]
    listed = f"{', '.join(named[:-1])} {joiner} {named[-1]}"
    return f"Який саме: {listed}?" if uk else f"Which one: {listed}?"


__all__ = [
    "UNNAMED_CHOICES",
    "acted_board_ids",
    "archived_card_posts",
    "board_candidates",
    "board_refs",
    "board_standing_block",
    "calendar_choices",
    "day_choices",
    "of_kind",
    "local_label",
    "mark_archived_board_numbers",
    "last_acted_post",
    "unnamed_post",
    "name_acted_posts",
    "LAST_ACTED_POSTS_KEY",
    "number_results",
    "remember_acted_posts",
    "which_one_line",
]
