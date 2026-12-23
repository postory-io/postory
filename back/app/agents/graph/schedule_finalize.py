"""The SCHEDULE branch's reply; its cards are ``schedule_cards``'.

Code composes the reply from the ops' result codes (``services/studio_actions``
``ActionResult``); a fast model then rewrites that draft as a person would say it in
this chat, its facts the draft and the results alone (``schedule_reply``).
When it cannot (a click turn, an error, an unusable answer), code's text goes out:
English and Ukrainian fixed here, any other language the English translated by
``localize_reply``. Times are the user's chat timezone.

A schedule turn writes no post, so it is never billed (``mark_noop``), like MANAGE.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Optional

from google.adk.agents.context import Context
from google.adk.events import Event

from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY, TURN_ACTIONS_KEY, chat_zone
from app.agents.graph.pipeline.copy_versions import fit_copies
from app.agents.graph.schedule_refusals import (  # noqa: F401
    asks_user, change_ask, choice_list, merge_archived, merge_back_to_drafts, planner_question, refusal_line,
    _nothing_line, _queued_line)
from app.agents.graph.credit_refusals import merge_credit_refusals
from app.agents.graph.pipeline.usage_state import mark_noop
from app.agents.graph.reply_language import TURN_LANGUAGE_KEY, WRITE_FOR_SLOT, is_ukrainian, localize_reply
from app.agents.shared.connected_accounts import connected_accounts, connected_known
from app.agents.shared.networks import network_name
from app.agents.graph.schedule_cards import (  # noqa: F401 — the cards' home; importers read them here
    ACTION_CARDS_LOG_MAX, _RECONNECT, build_cards, log_cards)
from app.agents.shared.constants import ACTION_CARDS_LOG_KEY, UI_LOCALE_KEY

logger = logging.getLogger(__name__)

_EN_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_UK_DAYS = ("пн", "вт", "ср", "чт", "пт", "сб", "нд")
_EN_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_UK_MONTHS = ("січ.", "лют.", "бер.", "квіт.", "трав.", "черв.", "лип.", "серп.", "вер.", "жовт.", "лист.", "груд.")


def reply_uk(state: Any) -> bool:
    """This reply goes out in Ukrainian.

    The router's read of this turn's words decides (``TURN_LANGUAGE_KEY``, and the
    kept ``_reply_language`` it writes). A turn the router did not read — a button
    (Queue, Publish now, Delete forever), a dev stub — has no words to tell by:
    the UI locale the page sent stands in for it, as ``sticky_language`` and the
    rescue line read it, else the language kept from the chat's last typed turn.
    Structured fields only."""
    if not state.get(TURN_LANGUAGE_KEY) and str(state.get(UI_LOCALE_KEY) or "").casefold() == "uk":
        return True
    return is_ukrainian(state)


def _when(state: Any, value: Optional[str], uk: bool) -> str:
    if not value:
        return ""
    try:
        at = datetime.fromisoformat(str(value)).astimezone(chat_zone(state))
    except ValueError:
        return ""
    clock = f"{at.hour}:{at.minute:02d}"
    if uk:
        return f"{_UK_DAYS[at.weekday()]} {at.day} {_UK_MONTHS[at.month - 1]}, {clock}{_said_zone(state, at, uk)}"
    return f"{_EN_DAYS[at.weekday()]} {_EN_MONTHS[at.month - 1]} {at.day}, {clock}{_said_zone(state, at, uk)}"


def _said_zone(state: Any, at: datetime, uk: bool) -> str:
    """" (15:00 UTC)": the time in the zone the user said it in (``action_settings.named_zone``), when that clock
    differs from the chat's; its day too when that differs."""
    from app.agents.action_settings import named_zone
    from app.agents.graph.agent_v2.named_zone import zone_label, zone_of

    name = named_zone(state).get("zone")
    zone = zone_of(name) if name else None
    if zone is None:
        return ""
    there = at.astimezone(zone)
    if there.utcoffset() == at.utcoffset():
        return ""
    day = "" if there.date() == at.date() else (
        f"{there.day} {_UK_MONTHS[there.month - 1]}, " if uk else f"{_EN_MONTHS[there.month - 1]} {there.day}, ")
    return f" ({day}{there.hour}:{there.minute:02d} {zone_label(name)})"


def _day(state: Any, value: Optional[str], uk: bool, year: bool = False) -> str:
    """"Dec 14"; with ``year``, "Feb 10, 2027" for a day not in this year (a first day the user named)."""
    try:
        at = datetime.fromisoformat(str(value)).astimezone(chat_zone(state))
    except (TypeError, ValueError):
        return ""
    other = f", {at.year}" if year and at.year != datetime.now(chat_zone(state)).year else ""
    return f"{at.day} {_UK_MONTHS[at.month - 1]}{other}" if uk else f"{_EN_MONTHS[at.month - 1]} {at.day}{other}"


def _nets(state: Any, ids: list) -> str:
    """"X, Threads" — the networks of ``ids`` in the accounts' own order (``SCHEDULE_ACCOUNTS_KEY``,
    ``studio_plan.in_account_order``), never a result's; a network the user has two or more accounts on
    (``connected_accounts``) by handle: "Threads @a, Threads @b"."""
    names, handles = dict(state.get(SCHEDULE_ACCOUNTS_KEY) or {}), {}
    for account in connected_accounts(state):  # an account the chat does not hold
        names.setdefault(str(account.get("id")), account.get("platform"))
        handles[str(account.get("id"))] = account.get("username")
    # ``network_name``: a preview network's account (YouTube, Pinterest) is named too — ``provider_of`` is None there.
    net = {cid: network_name(pl) for cid, pl in names.items() if pl}
    twice = [net.get(cid) for cid in handles]
    seen = [f"{net[cid]} @{handles[cid]}" if twice.count(net[cid]) > 1 and handles.get(cid) else net[cid]
            for cid in net if cid in {str(c) for c in ids or []}]
    return ", ".join(dict.fromkeys(name for name in seen if name))


def _range(state: Any, params: dict, uk: bool) -> str:
    from datetime import timedelta

    start = _day(state, params.get("from"), uk)
    try:
        last = (datetime.fromisoformat(params["to"]) - timedelta(seconds=1)).isoformat()
    except (KeyError, TypeError, ValueError):
        return start
    end = _day(state, last, uk)
    return start if start == end else f"{start} – {end}"


def no_account_line(state: Any, uk: bool) -> str:
    """The chat has no account to act for: none connected at all, or some connected
    and none chosen in this chat — each said with its real place (
    one line named "the accounts button under the message box", which a user with
    no account does not have, and an "Accounts" page the nav calls Channels). Read
    from the user's connected accounts (``connected_accounts``), never words."""
    from app.agents.shared.connected_accounts import connected_accounts

    accounts = connected_accounts(state)
    if not accounts and connected_known(state):
        return ("У вас ще немає підключеного акаунта — підключіть його на сторінці «Канали» "
                "і попросіть мене ще раз." if uk
                else "You have no social account connected yet — connect one on the Channels page, "
                "then ask me again.")
    if not accounts:
        # The list could not be read: name both places.
        return ("Для цього чату не вибрано акаунт — виберіть його кнопкою «Писати для» внизу ліворуч у полі "
                "повідомлення або підключіть на сторінці «Канали»." if uk
                else f"No account is chosen for this chat — pick one with the {WRITE_FOR_SLOT} button at the "
                "bottom left of the message box, or connect one on the Channels page.")
    return ("Для цього чату не вибрано акаунт — виберіть його кнопкою «Писати для» внизу ліворуч у полі "
            "повідомлення і попросіть мене ще раз." if uk
            else f"No account is chosen for this chat — pick one with the {WRITE_FOR_SLOT} button at the "
            "bottom left of the message box, then ask me again.")


def _uk_noun(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def _pace_notes(state: Any, params: dict, uk: bool) -> str:
    """The pace warnings a schedule or move the user timed carries (``pace_ops.pace_for``: warned,
    never refused), one sentence per kind and time, naming its accounts."""
    notes, groups = [], {}
    for w in params.get("pace_warnings") or []:
        groups.setdefault((w.get("code"), w.get("next_allowed_at")), []).append(w.get("connection_id"))
    for (code, next_at), ids in groups.items():
        nets = _nets(state, ids) or ("цей акаунт" if uk else "this account")
        nxt = _when(state, next_at, uk)
        if code == "duplicate_content":
            notes.append(f"Увага: такий самий текст виходить у {nets} протягом 24 годин — X може вважати це спамом."
                         if uk else f"Heads-up: the same text goes out on {nets} within 24 hours — X can treat it as spam.")
        elif code in ("daily_post_limit", "reply_daily_limit"):
            notes.append(f"Увага: {nets} тоді перевищить денний ліміт постів — це може зменшити охоплення; "
                         f"найближчий безпечний час {nxt}." if uk
                         else f"Heads-up: {nets} {'go' if len(ids) > 1 else 'goes'} past its daily post limit then — "
                         f"that can hurt reach; the next paced time is {nxt}.")
        else:
            notes.append(f"Увага: у {nets} уже є пост зовсім поруч із цим часом — такі часті пости можуть зменшити "
                         f"охоплення; найближчий безпечний час {nxt}." if uk
                         else f"Heads-up: {nets} {'have' if len(ids) > 1 else 'has'} another post very close to that "
                         f"time — posting this often can hurt reach; the next paced time is {nxt}.")
    return "".join(f" {note}" for note in notes)


def _times_apart(state: Any, params: dict, uk: bool) -> str:
    """"X Mon Nov 16, 9:00; Bluesky Mon Nov 16, 13:00" — a schedule whose accounts
    got different times (``studio_actions.schedule``'s ``params.times``), else ""."""
    times = [t for t in params.get("times") or [] if isinstance(t, dict) and t.get("at")]
    if len({t["at"] for t in times}) < 2:
        return ""
    order = list((state.get(SCHEDULE_ACCOUNTS_KEY) or {}).keys())
    times.sort(key=lambda t: order.index(str(t.get("connection_id"))) if str(t.get("connection_id")) in order else len(order))
    return "; ".join(
        f"{_nets(state, [t.get('connection_id')]) or ('акаунт' if uk else 'account')} {_when(state, t['at'], uk)}"
        for t in times
    )


def result_line(state: Any, r: dict, uk: bool) -> str:
    """One result as one sentence, from its code (module docstring)."""
    code = r.get("code") or "failed"
    params = r.get("params") or {}
    when = _when(state, r.get("at"), uk)
    nets = _nets(state, r.get("connection_ids") or [])
    on = (f" у {nets}" if uk else f" on {nets}") if nets else ""
    # The post's board number (``schedule_targets.number_results``): a single-post line
    # names it ("Cancelled post 2 — …"); a calendar post off the board has none.
    n = r.get("board_n")
    from app.agents.graph.pipeline.schedule_settings_ops import settings_line  # a card's network settings
    from app.agents.graph.pipeline.schedule_setup_ops import setup_line  # a card's accounts, shared text
    from app.agents.graph.pipeline.schedule_fix_ops import fix_line  # "fix them"

    if (line := fix_line(state, r, uk)) is not None:
        return line
    if (line := settings_line(state, r, uk)) is not None:
        return line
    if (line := setup_line(state, r, uk)) is not None:
        return line
    if code == "draft_saved":
        if params.get("not_scheduled") and when:  # a generate_post request's (generation_schedule)
            post = (f"Пост {n} — чернетка" if uk else f"Dated post {n} as a draft") if n else ("Чернетка" if uk else "Dated it as a draft")
            line = f"{post} на {when}, не заплановано." if uk else f"{post} for {when}; it is not scheduled."
            if params["not_scheduled"] == "needs_account":  # none connected (``schedule_ops._date_with_no_account``)
                line += (" Щоб опублікувати його, підключіть акаунт на сторінці «Канали»." if uk
                         else " To publish it, connect an account on the Channels page.")
            return line
        if params.get("unscheduled"):
            if n:
                return (f"Пост {n} збережено в чернетки — заплановану публікацію скасовано." if uk
                        else f"Saved post {n} to drafts — its scheduled publish is cancelled.")
            return ("Збережено в чернетки — заплановану публікацію скасовано." if uk
                    else "Saved to drafts — its scheduled publish is cancelled.")
        if n:
            return f"Пост {n} збережено в чернетки." if uk else f"Saved post {n} to drafts."
        return "Збережено в чернетки." if uk else "Saved to drafts."
    if code == "scheduled":
        post = (f"Пост {n} заплановано" if uk else f"Scheduled post {n}") if n else ("Заплановано" if uk else "Scheduled")
        return (f"{post} на {when}{on}." if uk else f"{post} for {when}{on}.") + _pace_notes(state, params, uk)
    if code == "queued":
        # The first day the user held the queue to (``schedule_queue.queue_start``),
        # named so a kept date is seen kept.
        since = _day(state, params.get("from"), uk, year=True) if params.get("from") else ""
        uk_from, en_from = (f" з {since}", f" from {since}") if since else ("", "")
        apart = _times_apart(state, params, uk)
        if apart and n:
            return (f"Пост {n} у черзі: {apart} — найближчі вільні слоти{uk_from}." if uk
                    else f"Queued post {n}: {apart} — each account's next free slot{en_from}.")
        if apart:
            return (f"У черзі: {apart} — найближчі вільні слоти{uk_from}." if uk
                    else f"Queued: {apart} — each account's next free slot{en_from}.")
        # Where the time came from (``schedule_queue.queue_time``): its placed slot,
        # the next day the plan leaves free, or the pace's next free slot.
        why = {
            "placed": ("час, на який його розплановано", "the time it was planned for"),
            "spread": (f"найближчий вільний день у плані{uk_from}", f"the next free day in your plan{en_from}"),
        }.get(params.get("slot"), (f"найближчий вільний слот{uk_from}", f"the next free slot{en_from}"))
        if n:
            line = f"Пост {n} у черзі на {when}{on} — {why[0]}." if uk else f"Queued post {n} for {when}{on} — {why[1]}."
        else:
            line = f"У черзі на {when}{on} — {why[0]}." if uk else f"Queued for {when}{on} — {why[1]}."
        return line + _pace_notes(state, params, uk)
    if code == "moved":
        if n:
            line = f"Пост {n} перенесено на {when}." if uk else f"Moved post {n} to {when}."
        else:
            line = f"Перенесено на {when}." if uk else f"Moved to {when}."
        if params.get("draft"):  # its date alone: nothing goes out then (``studio_post_ops.move_draft``)
            line += " Це чернетка — публікацію не заплановано." if uk else " It is a draft — not scheduled to publish."
        return line + _pace_notes(state, params, uk)
    if code == "retried":
        return f"Post {n} goes out again {when}{on}." if n else f"That post goes out again {when}{on}."
    if code == "duplicated":
        src, made = params.get("source_board_n"), (f"post {n} on the board" if n else "a new draft on the board")
        made += f", on {nets}" if params.get("retargeted") and nets else ""  # "for LinkedIn" (tester1)
        return f"Made a copy of post {src} — it's {made}." if src else f"Made a copy — it's {made}."
    if code == "opened":
        what, ask = (f"Your {when}{on} post" if when else "That post"), change_ask(state)
        return f"{what} is post {n} on the board now{ask}." if n else f"{what} is on the board now{ask}."
    if code == "cancelled":
        # ``studio_actions.cancel_delivery``'s params: the post's deliveries still
        # live on other accounts, and whether it is a draft again (a result logged
        # before they existed reads as the whole post cancelled).
        live = params.get("still_live") or []
        if live and n:
            rest = _nets(state, live)
            if uk:
                return (f"Пост {n} скасовано{on} — у {rest} він досі в черзі." if rest
                        else f"Пост {n} скасовано{on} — в інших акаунтах він досі в черзі.")
            return (f"Cancelled post {n}{on} — still queued on {rest}." if rest
                    else f"Cancelled post {n}{on} — still queued on its other accounts.")
        if live:
            rest = _nets(state, live)
            if uk:
                return (f"Скасовано{on} — у {rest} пост досі в черзі." if rest
                        else f"Скасовано{on} — в інших акаунтах пост досі в черзі.")
            return (f"Cancelled{on} — still queued on {rest}." if rest
                    else f"Cancelled{on} — still queued on its other accounts.")
        if params.get("draft", True) and n:
            return f"Пост {n} скасовано — він знову в чернетках." if uk else f"Cancelled post {n} — it's back in your drafts."
        if params.get("draft", True):
            return ("Скасовано — пост знову в чернетках." if uk
                    else "Cancelled — the post is back in your drafts.")
        if n:
            return f"Пост {n} скасовано{on}." if uk else f"Cancelled post {n}{on}."
        return f"Скасовано{on}." if uk else f"Cancelled{on}."
    if code == "cancel_requested":
        return ("Пост уже публікується: я попросив зупинити, але він ще може вийти." if uk
                else "It's already publishing, so I asked to stop it — it may still go out.")
    if code == "calendar_shown":
        span = _range(state, params, uk)
        s, d, f = int(params.get("scheduled") or 0), int(params.get("drafts") or 0), int(params.get("free_slots") or 0)
        if uk:
            return (f"План на {span} відкрито праворуч: заплановано {s}, чернеток {d}, "
                    f"вільних слотів {f}.")
        return f"Your plan for {span} is open on the right: {s} scheduled, {d} drafts, {f} free slots."
    if code == "slots_shown":
        slots = params.get("slots") or []
        off = ", ".join(str(a) for a in params.get("slots_off") or [])
        if off and not slots:  # English only
            return f"Posting slots are off for {off}, so there are no free slots — posts there go out at the time you pick."
        if not slots:
            span = _range(state, params, uk)
            return f"Вільних слотів на {span} немає." if uk else f"No free slots for {span}."
        listed = ", ".join(
            f"{_when(state, s.get('at'), uk)} ({_nets(state, [s.get('connection_id')])})".replace(" ()", "")
            for s in slots
        )
        return (f"Найближчі вільні слоти: {listed}. Тиждень — у вкладці «План»." if uk
                else f"Your next free slots: {listed}. The Plan tab shows the week.")
    # Publish now (studio_publish): the offer, the click's dispatch and the offer and the click's dispatch.
    if code == "publish_offered" and n and not params.get("retry"):  # a retry's offer: refusal_line
        return (f"Пост {n} готовий до публікації{on} — перевірте превʼю нижче й натисніть «Опублікувати зараз»." if uk
                else f"Post {n} is ready to publish{on} — check the preview below and press Publish now.")
    if code == "publish_offered" and not params.get("retry"):
        return (f"Готово до публікації{on} — перевірте превʼю нижче й натисніть «Опублікувати зараз»." if uk
                else f"Ready to publish{on} — check the preview below and press Publish now.")
    if code == "publishing" and n:
        return f"Публікую пост {n}{on} — статус нижче." if uk else f"Publishing post {n}{on} now — the status is below."
    if code == "publishing":
        return f"Публікую{on} — статус нижче." if uk else f"Publishing{on} now — the status is below."
    from app.agents.graph.pipeline.schedule_card_ops import card_line  # a card's issues, a failure's reason

    return card_line(state, r, uk) or refusal_line(state, r, uk)


def _posts_named(numbers: list, uk: bool) -> str:
    """"post 2" · "posts 1 and 3" · "posts 1, 2 and 4" (uk: "…" · "…")."""
    numbers = sorted({int(n) for n in numbers if n})
    if not numbers:
        return ""
    if len(numbers) == 1:
        return f"пост {numbers[0]}" if uk else f"post {numbers[0]}"
    listed = f"{', '.join(map(str, numbers[:-1]))} {'і' if uk else 'and'} {numbers[-1]}"
    return f"пости {listed}" if uk else f"posts {listed}"


def merge_needs_time(results: list[dict]) -> list[dict]:
    """One "which time?" line for every post still without a time: the turn's
    ``needs_time`` results join into the first, their board numbers in ``params.board_ns``."""
    merged: list[dict] = []
    first: Optional[dict] = None
    for r in results:
        if r.get("code") != "needs_time":
            merged.append(r)
            continue
        if first is None:
            first = {**r, "params": {**(r.get("params") or {}), "board_ns": []}}
            merged.append(first)
        if r.get("board_n"):
            first["params"]["board_ns"].append(r["board_n"])
    return merged


def _merge_cancels(results: list[dict]) -> list[dict]:
    """One reply line per cancelled post: a turn cancels a post's deliveries one
    at a time, so its results join into the first one — every account cancelled,
    and what the last cancel left live (the post's state once the turn is done)."""
    merged: list[dict] = []
    by_post: dict[str, dict] = {}
    for r in results:
        post_id = r.get("post_id")
        if r.get("code") != "cancelled" or not post_id:
            merged.append(r)
            continue
        first = by_post.get(str(post_id))
        if first is None:
            first = by_post[str(post_id)] = {**r, "connection_ids": list(r.get("connection_ids") or [])}
            merged.append(first)
            continue
        first["connection_ids"] += [c for c in r.get("connection_ids") or [] if c not in first["connection_ids"]]
        first["params"] = r.get("params") or {}
    return merged


#: The archive offer and a "which one?" list in the model's draft: carried verbatim (post text inside).
_OFFER_SLOT, _CHOICES_SLOT = "[[ARCHIVE_OFFER]]", "[[CHOICES]]"


def compose(state: Any, results: list[dict], summary: dict, uk: bool, slotted: bool = False) -> tuple[str, str, dict]:
    """The reply's text from the turn's results, the planner's question it holds ('' for none), and
    with ``slotted`` (the model's draft, ``schedule_reply``) the post-text blocks as slots."""
    from app.agents.graph.pipeline.archive_offer import offer_text, offered_posts
    from app.agents.graph.pipeline.fit_offer import merge_too_long
    from app.agents.graph.pipeline.schedule_fix_ops import merge_fix_asks

    slots: dict[str, str] = {}
    if not results:
        asked = planner_question(summary)
        text = asked or _nothing_line(summary, uk)
        listed = choice_list(summary)
        if slotted and listed and listed in text:
            slots[_CHOICES_SLOT], text = listed, text.replace(listed, _CHOICES_SLOT)
        return text, asked, slots
    merged = merge_credit_refusals(merge_archived(merge_needs_time(merge_back_to_drafts(_merge_cancels(results)))))
    merged = merge_too_long(merge_fix_asks(state, merged))
    lines = [result_line(state, r, uk) for r in merged if r.get("code") != "archive_offered"]
    if offered_posts(state):  # every archive asked for is one offer under the reply, its posts listed
        offer = offer_text(state, offered_posts(state), uk=uk)
        if slotted:
            slots[_OFFER_SLOT], offer = offer, _OFFER_SLOT
        lines.append(offer)
    # One paragraph each: the chat renders a single newline as a space.
    return "\n\n".join(dict.fromkeys(line for line in lines if line)), "", slots


def uk_template(state: Any, results: list[dict], summary: dict) -> tuple[str, dict]:
    """The Ukrainian template reply for ``localize_reply``: each paragraph code words in Ukrainian
    pinned verbatim (never re-translated), each it words in English alone (the
    lines) left to the translator, post text slotted — a "which one?" went out in
    English in a Ukrainian chat. Paragraphs that do not pair: all pinned, as before."""
    uk_text, _, post_slots = compose(state, results, summary, True, slotted=True)
    en_text, _, _ = compose(state, results, summary, False, slotted=True)

    def fill(text: str) -> str:
        for key, value in post_slots.items():
            text = text.replace(key, value)
        return text

    uk_parts, en_parts = uk_text.split("\n\n"), en_text.split("\n\n")
    if len(uk_parts) != len(en_parts):
        return "[[SCHEDULE]]", {"[[SCHEDULE]]": fill(uk_text)}
    parts, pinned = [], {}
    for i, (uk_part, en_part) in enumerate(zip(uk_parts, en_parts)):
        if uk_part == en_part:  # English alone (translated), or a post slot alone (carried)
            parts.append(en_part)
        else:
            pinned[f"[[UK{i}]]"] = fill(uk_part)
            parts.append(f"[[UK{i}]]")
    message = "\n\n".join(parts)
    return message, {**pinned, **{k: v for k, v in post_slots.items() if k in message}}


async def schedule_finalize_node(ctx: Context, node_input: Any):
    """Compose the reply and log its cards: the model writes it from code's draft and the results
    (``schedule_reply``); a click turn or a failed write sends code's text."""
    from app.agents.graph.pipeline.image_first import with_image_text
    from app.agents.graph.schedule_reply import schedule_facts, written_reply

    state = ctx.state
    mark_noop(state)
    from app.agents.graph.pipeline.schedule_fix_ops import writer_ran

    if writer_ran(state.get(TURN_ACTIONS_KEY) or []):  # "fix them" shortened a text: billed as an edit
        state["_noop"] = False
    uk = reply_uk(state)
    summary = node_input if isinstance(node_input, dict) else {}
    results = list(state.get(TURN_ACTIONS_KEY) or [])
    refused = await fit_copies(ctx, state, results)  # a copy "for LinkedIn": its text as LinkedIn's version (writer runs here)
    from app.agents.graph.pipeline.edit_first import settle_open  # several opened for a change: which one?

    settle_open(state, results)
    from app.agents.graph.pipeline.blocker_line import setup_line as blocker_line

    from app.agents.graph.pipeline.fit_offer import mark_offered

    mark_offered(state, results)
    # A changed post that won't go out: code's one line, added after the reply as written (a rewrite reworded it).
    blockers = await blocker_line(state, results)
    text, asked, _ = compose(state, results, summary, uk)
    log_cards(state, build_cards(state, results))
    logger.info("[GRAPH] schedule_finalize: %s", text[:200])
    # Code's text for the model, in Ukrainian where code has it, so no English date is there to copy.
    draft, _, slots = compose(state, results, summary, uk, slotted=True)
    draft, slots = with_image_text(state, draft, slots)
    from app.agents.graph.pipeline.schedule_which_post import edit_pending

    # A calendar edit's "which one?" keeps code's list as written: a model-written one glued its first line to the
    # intro ("Pick one below. - Fri Nov 27, 09:00 …").
    # The same for its "which one?" under the planner's own line, which may claim the change made.
    listed = not results and edit_pending(state) and (
        summary.get("error_code") == "needs_post" or bool(asked and choice_list(summary)))
    # A "none on that day" line ("No Bluesky post failed on Fri Nov 27.") goes out as written: the rewrite shortened
    # it to "There's no Bluesky post for Fri Nov 27." over a Bluesky draft that Friday (2/2).
    said = not results and summary.get("error_code") == "post_not_found" and bool(summary.get("error"))
    # A network setting's lines go out as code wrote them, the stored value in the card's words: the rewrite turned
    # "Who can reply: Accounts you follow" into "followers can reply", the opposite audience.
    said = said or any(r.get("op") == "set_settings" for r in results)
    reply = None if listed or said else await written_reply(state, branch="schedule", draft=draft, slots=slots,
                                                    facts=schedule_facts(state, results, summary, uk), uk=uk)
    if reply is None and asked and not results and edit_pending(state):
        # The planner's own line for a calendar edit no op ran for may claim the change made: only
        # the model, told nothing changed, rewrites it (no list to keep); else code's line and list go out.
        from app.agents.graph.schedule_refusals import edit_not_made_text

        message, slots = with_image_text(state, edit_not_made_text(summary))
        reply = await localize_reply(state, message, slots)
    if reply is None and uk and not asked:
        # Fixed Ukrainian carried verbatim, English-only lines translated; an image drawn first
        # this turn (image_first) leads it.
        message, slots = with_image_text(state, *uk_template(state, results, summary))
        reply = await localize_reply(state, message, slots)
    elif reply is None:
        # The planner's question is in the language it wrote: translated to the reply's.
        message, slots = with_image_text(state, text)
        reply = await localize_reply(state, message, slots, model_written=bool(asked))
    from app.agents.graph.pipeline.edit_first import after_open  # "edit my Friday post": opened, edit next

    if await after_open(state, results, reply):
        return Event(route="EDIT")
    for line in (blockers, refused):
        if line:
            reply = f"{reply}\n\n{await localize_reply(state, line)}"
    return Event(message=reply)


__all__ = [
    "ACTION_CARDS_LOG_KEY",
    "ACTION_CARDS_LOG_MAX",
    "asks_user",
    "build_cards",
    "compose",
    "log_cards",
    "merge_needs_time",
    "planner_question",
    "reply_uk",
    "result_line",
    "schedule_finalize_node",
]
