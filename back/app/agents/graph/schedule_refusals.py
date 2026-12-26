"""The SCHEDULE reply's refusal lines, and what a turn that planned nothing says
(split from ``schedule_finalize``, whose ``result_line`` answers the ok codes and
hands every other code here). Fixed words per code, never a model's;
the lines are English only.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Optional

from app.agents.graph.credit_refusals import credit_line, refused_rows
from app.agents.graph.pipeline.op_accounts import which_account_line
from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY, chat_zone
from app.agents.graph.pipeline.schedule_targets import which_one_line
from app.agents.graph.reply_language import quoted
from app.agents.shared.connected_accounts import cached_connected_accounts, connected_known

_VERBS = {"schedule": "scheduled", "schedule_next_slot": "queued", "move": "moved", "cancel": "cancelled",
          "delete": "deleted", "save_draft": "saved", "retry": "retried", "duplicate": "copied"}


def _skipped(params: dict) -> str:
    """"Posts 11–14 weren't scheduled — ask again for them." (``schedule_ops.skipped_numbers``)."""
    numbers = sorted(int(n) for n in params.get("skipped") or [])
    verb = _VERBS.get(str(params.get("op")), "done")
    if len(numbers) == 1:
        return f"Post {numbers[0]} wasn't {verb} — ask again for it."
    run = numbers == list(range(numbers[0], numbers[-1] + 1))
    from app.agents.graph.schedule_finalize import _posts_named  # finalize imports this module

    named = f"Posts {numbers[0]}–{numbers[-1]}" if run else _posts_named(numbers, False).capitalize()
    return f"{named} weren't {verb} — ask again for them."


def past_proposal(state: Any, value) -> str:
    """"tomorrow at 9:00" — the time an ``in_past`` reply proposes for a time gone earlier today,
    else ''. Its words join the request the next turn may quote, so "yes" schedules it."""
    try:
        at = datetime.fromisoformat(str(value)).astimezone(chat_zone(state))
    except (TypeError, ValueError):
        return ""
    return f"tomorrow at {at.hour}:{at.minute:02d}" if at.date() == datetime.now(chat_zone(state)).date() else ""


def _queued_line(state: Any, params: dict) -> str:
    """"Mon Nov 23, 9:00 on X, Bluesky; Tue Nov 24, 10:00 on LinkedIn" — an archive's cancelled
    deliveries, one time once with its networks (was one clause per delivery, tester1)."""
    from app.agents.graph.schedule_finalize import _nets, _when  # finalize imports this module

    times: dict = {}
    for q in params.get("cancelled") or []:
        if isinstance(q, dict):
            times.setdefault(q.get("at"), []).append(q.get("connection_id"))
    return "; ".join(f"{_when(state, at, False)} on {_nets(state, ids) or 'an account'}" for at, ids in times.items())


def merge_back_to_drafts(results: list[dict]) -> list[dict]:
    """Posts cancelled back to drafts, two or more: one line — "Cancelled posts 1, 2 and 3 — they're back
    in your drafts." for board posts, "Cancelled 3 posts — …" with calendar ones among them (each said
    its own line, tester1 off the board, QA on it)."""
    off = [r for r in results if r.get("code") == "cancelled"
           and not (r.get("params") or {}).get("still_live") and (r.get("params") or {}).get("draft", True)]
    count = len({str(r.get("post_id")) for r in off})
    if count < 2:
        return results
    ns = sorted({int(r["board_n"]) for r in off if r.get("board_n")})
    first = off[0]
    return [({**first, "code": "cancelled_many", "params": {"count": count, "board_ns": ns if len(ns) == count else []}}
             if r is first else r) for r in results if r is first or r not in off]


def not_done_line(params: dict, done=()) -> str:
    """"Posts 2 and 3 weren't moved." — the posts a Stop cut off (``run_plan``'s ``stopped``), else ''."""
    from app.agents.graph.schedule_finalize import _posts_named  # finalize imports this module

    numbers = [int(n) for n in params.get("skipped") or [] if n and int(n) not in done]
    if not numbers:
        return ""
    verb = _VERBS.get(str(params.get("op")), "done")
    return f"{_posts_named(numbers, False).capitalize()} {'wasn' if len(numbers) == 1 else 'weren'}'t {verb}."


def _past_line(state: Any, value) -> str:
    """"9:00 today has already passed — did you mean tomorrow at 9:00?" (``in_past``)."""
    from app.agents.graph.schedule_finalize import _when  # finalize imports this module

    if proposal := past_proposal(state, value):
        return f"{proposal.removeprefix('tomorrow at ')} today has already passed — did you mean {proposal}?"
    if not _when(state, value, False):
        return "That time has already passed — tell me one ahead."
    return f"{_when(state, value, False)} has already passed — tell me a time ahead."


def change_ask(state: Any) -> str:
    """The opened post's "— tell me what to change", left out when this turn's edit makes the
    change next ("edit my Friday post", ``edit_first.after_open``) or a setup op of this turn made it
    ("set the topic on my Friday post" opens it)."""
    from app.agents.graph.pipeline.edit_first import EDIT_AFTER_KEY
    from app.agents.graph.pipeline.schedule_ops import TURN_ACTIONS_KEY
    from app.agents.graph.pipeline.schedule_settings_ops import SETTINGS_OPS
    from app.agents.graph.pipeline.schedule_setup_ops import SETUP_OPS

    if any(r.get("op") in (*SETUP_OPS, *SETTINGS_OPS) for r in state.get(TURN_ACTIONS_KEY) or []
           if isinstance(r, dict)):
        return ""
    return "" if isinstance(state.get(EDIT_AFTER_KEY), dict) else " — tell me what to change"


#: The archive's codes: an archive offer's click, restore, and what a post that went out
#: or sits in the Archive cannot take. English only.
_ARCHIVE_CODES = ("archived", "restored", "went_out", "in_archive", "already_archived", "not_archived",
                  "manual_only", "archive_offer_spent")
#: An archive offer's click: a post it left, by its own words (``refusal_line``).
_OFFER_REFUSALS = {
    "post_archived": "{post} is already in your Archive, so I left it alone.",
    "published_stays": "{post} is already published — it stays on the network; I can't delete it there.",
    "not_found": "I couldn't find {post} any more, so I left it alone.",
    "failed": "I couldn't archive {post} — try again.",
}
_DONE_WORDS = {"move": "moved", "cancel": "cancelled", "open": "edited", "restore": "restored",
               "schedule": "scheduled", "schedule_next_slot": "queued", "publish_now": "published again",
               "retry": "retried"}


def _quoted(params: dict) -> str:
    """'"How we ship…"' — the post by its start, else "That post"."""
    preview = " ".join(str(params.get("preview") or "").split())
    return quoted(f"{preview[:60]}{'…' if len(preview) > 60 else ''}") if preview else "That post"


#: Preflight issue codes that mean a part holds no words (``post_delivery_validation``).
_NO_TEXT_ISSUES = frozenset({"empty_part", "no_parts"})


def _calendar_post_name(state: Any, item: dict, uk: bool) -> str:
    """A calendar post off the board by its first words, else its date, else the day its draft was made."""
    from app.agents.graph.schedule_finalize import _day, _when  # finalize imports this module

    preview = " ".join(str(item.get("preview") or "").split())
    if preview:
        return quoted(f"{preview[:40]}{'…' if len(preview) > 40 else ''}")
    if when := _when(state, item.get("at"), uk):
        return f"Ваша чернетка на {when}" if uk else f"Your draft for {when}"
    if made := _day(state, item.get("made_at"), uk):
        return f"Ваша чернетка від {made}" if uk else f"Your draft from {made}"
    return "Цей пост" if uk else "That post"


def calendar_preflight_line(state: Any, r: dict, uk: bool) -> str:
    """A calendar post (off the board) the preflight refused: which post, why in plain words (its issue codes,
    never their words) and a step this chat can take — the chat cannot open the composer."""
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY
    from app.agents.graph.schedule_finalize import _nets  # finalize imports this module

    pid = str(r.get("post_id") or "")
    item = next((i for i in state.get(SCHEDULE_LIST_KEY) or [] if isinstance(i, dict)
                 and pid in (str(i.get("post_id") or ""), str(i.get("scheduled_post_id") or ""))), {})
    name, nets = _calendar_post_name(state, item, uk), _nets(state, r.get("connection_ids") or [])
    issues = {str(i) for i in r.get("issues") or []}
    publish = r.get("op") == "publish_now"
    if issues & _NO_TEXT_ISSUES and not str(item.get("preview") or "").strip():
        if uk:
            return (f"{name} не має тексту — нема чого {'публікувати' if publish else 'планувати'}. "
                    "Надішліть сюди текст поста або тему й час — я напишу пост і запланую його.")
        return (f"{name} has no text, so there's nothing to {'publish' if publish else 'schedule'}. "
                "Paste the post's text here, or give me a topic and a time, and I'll write it and schedule it.")
    if "text_too_long" in issues and nets and not issues & _NO_TEXT_ISSUES:
        # Fixed from here as it is: ``fix_issues`` opens the post onto the board itself.
        from app.agents.graph.pipeline.fit_offer import splits

        parts = any(splits(state, c) for c in r.get("connection_ids") or [])
        if uk:
            return (f"{name} задовгий для {nets}, тож я не можу {'опублікувати' if publish else 'запланувати'} це. "
                    + ("Можу розбити його там на частини, зберігши кожне слово, або скоротити. Як краще?" if parts
                       else "Можу скоротити його, щоб він вліз. Скоротити?"))
        return (f"{name} is too long for {nets}, so I can't {'publish' if publish else 'schedule'} it. "
                + ("I can split it into parts there, every word kept, or shorten it. Which one?" if parts
                   else "I can shorten it to fit. Shall I?"))
    if uk:
        why = ("має порожню частину" if issues & _NO_TEXT_ISSUES else
               "задовгий" if "text_too_long" in issues else "не проходить перевірку мережі")
        return (f"{name} {why}, тож я не можу {'опублікувати' if publish else 'запланувати'} це. "
                "Скажіть «відкрий його» — я перенесу його в цей чат, і ви скажете, що змінити.")
    why = ("has an empty part" if issues & _NO_TEXT_ISSUES else
           "is too long" if "text_too_long" in issues else
           f"doesn't pass {nets}'s checks" if nets else "doesn't pass the network's checks")
    return (f"{name} {why}, so I can't {'publish' if publish else 'schedule'} it. "
            'Say "open it" and I\'ll bring it into this chat, then tell me what to change.')


#: A schedule by kind with no post here that can go out (``schedule_which_post.NOTHING_TO_SCHEDULE``).
NOTHING_TO_SCHEDULE_LINE = ("There's no post here to schedule yet. Paste its text, or give me a topic and a time, "
                            "and I'll write it and schedule it.")
NOTHING_TO_SCHEDULE_LINE_UK = ("Тут ще немає поста, який можна запланувати. Надішліть його текст або тему й час — "
                               "я напишу пост і запланую його.")


def restored_rows_line(state: Any, params: dict, *, scheduled: str, draft: str) -> Optional[str]:
    """What a restore did to each publish its archive cancelled (``studio_archive.restore_archived``'s
    ``rearmed`` / ``passed`` / ``refused``), every part said with its account and time: re-armed ones
    scheduled again (``scheduled``: the sentence's start), a time gone "has passed", a refused one "couldn't
    schedule it again", and the "schedule it for …" offer whenever one is not re-armed — the restore deleted
    those rows, so nothing else tells the user that account won't go out. ``draft``: the
    start when none is re-armed. None when the restore touched no publish."""
    rearmed, passed, refused = (params.get(k) or [] for k in ("rearmed", "passed", "refused"))
    line = (lambda rows: _queued_line(state, {"cancelled": rows}))
    if not (passed or refused):
        return f"{scheduled}: {line(rearmed)}." if rearmed else None
    rest = " and ".join([*([f"its time ({line(passed)}) has passed"] if passed else []),
                         *([f"I couldn't schedule it again ({line(refused)})"] if refused else [])])
    offer = 'say "schedule it for …" to ' + ("pick a new one" if passed else "retry")
    if rearmed:
        return f"{scheduled}: {line(rearmed)}. {rest[0].upper()}{rest[1:]}; {offer}."
    return f"{draft} — {rest}; {offer}."


def archive_line(state: Any, r: dict) -> str:
    """One archive result as one sentence (``_ARCHIVE_CODES``)."""
    from app.agents.graph.pipeline.archive_offer import forever_line
    from app.agents.graph.schedule_finalize import _nets, _when  # finalize imports this module

    code, params, n = r.get("code"), r.get("params") or {}, r.get("board_n")
    post = f"Post {n}" if n else _quoted(params)
    if code == "archived" and params.get("already"):
        return f"{post} is already in your Archive."
    if code == "archived" and params.get("count"):  # merge_archived
        cancelled = (f" Their scheduled publishes are cancelled ({_queued_line(state, params)})."
                     if params.get("cancelled") else "")
        return f"Moved {params['count']} posts to your Archive.{cancelled}"
    if code == "archived":
        cancelled = f" Its scheduled publish is cancelled ({_queued_line(state, params)})." if params.get("cancelled") else ""
        who = f"post {n}" if n else (_quoted(params) if params.get("preview") else "it")
        return f"Moved {who} to your Archive.{cancelled}"
    if code == "restored":
        if (was := params.get("was_board_n")) and was != n:
            # By the number the user asked for: "restore post 3" back as post 2.
            post = f"Post {was} (now post {n})" if n else f"Post {was}"
        told = restored_rows_line(state, params, scheduled=f"{post} is back and scheduled again",
                                  draft=f"{post} is back in your drafts")
        if told:
            short = refused_rows(r)  # its time not taken back for credits: what it needs, and the way to buy
            return f"{told}\n\n{credit_line(short, False)}" if short else told
        return f"{post} is back in this chat." if params.get("unsaved") else f"{post} is back in your drafts."
    if code == "went_out":
        nets, when = _nets(state, r.get("connection_ids") or []), _when(state, r.get("at"), False)
        out = " ".join(x for x in (f"on {nets}" if nets else "", f"on {when}" if when else "") if x)
        verb = _DONE_WORDS.get(str(r.get("op")), "changed")
        return f"{post} already went out{f' {out}' if out else ''}, so it can't be {verb}. I can make a copy to post again."
    if code == "in_archive":
        verb = _DONE_WORDS.get(str(r.get("op")), "changed").replace("restored", "changed")
        return f"{post} is in your Archive — say \"restore it\" first, then it can be {verb}."
    if code == "already_archived":
        return f"{post} is already in your Archive."
    if code == "not_archived":
        return f"{post} isn't in your Archive — there's nothing to restore."
    if code == "manual_only":
        return forever_line()
    return "That button has expired — ask me again if you still want those posts archived."


def merge_archived(results: list[dict]) -> list[dict]:
    """Two or more posts an archive offer's click archived: one line, "Moved 3 posts to your Archive."."""
    done = [r for r in results if r.get("ok") and r.get("code") == "archived"
            and not (r.get("params") or {}).get("already")]
    if len(done) < 2:
        return results
    merged = {**done[0], "params": {"count": len(done), "cancelled": [
        q for r in done for q in (r.get("params") or {}).get("cancelled") or []]}}
    return [merged if r is done[0] else r for r in results if r is done[0] or r not in done]


def _trial_line() -> str:
    """A post past the trial's posts on X: what the trial includes and the link that starts the plan."""
    from app.plans import TRIAL_X_POSTS
    from app.services.turn_credits import plan_link

    return f"Your trial includes {TRIAL_X_POSTS} posts on X, and this would go past them.\n\n{plan_link()}"


def unset_settings_line(state: Any, r: dict, uk: bool) -> Optional[str]:
    """A post held only by settings its network leaves to the user (``params.unset``: who can view a first TikTok
    post): asks for them by the card's own words and options, so the answer here is enough to send it."""
    from app.agents.graph.pipeline import schedule_settings as specs
    from app.agents.graph.schedule_finalize import _nets  # finalize imports this module

    ids = [str(i) for i in r.get("connection_ids") or []]
    keys = (r.get("params") or {}).get("unset") or []
    if not ids or not keys or {str(i) for i in r.get("issues") or []} != {"setting_required"}:
        return None
    held = {str(a.get("id")): a.get("platform") for a in cached_connected_accounts(state)}
    held.update(state.get(SCHEDULE_ACCOUNTS_KEY) or {})
    platforms = dict.fromkeys(held[i] for i in ids if held.get(i))
    asks, tiktok = [], False
    for platform in platforms:
        for key in (k for k in keys if k in specs.field_specs(platform)):
            options = specs.option_labels(platform, key)
            asks.append(f"“{specs.card_label(platform, key)}”" + (f" ({', '.join(options)})" if options else ""))
            tiktok = tiktok or (platform, key) == ("tiktok", "privacy_level")
    if not asks:
        return None
    nets, what = _nets(state, r.get("connection_ids") or []), ", ".join(dict.fromkeys(asks))
    publish = r.get("op") == "publish_now"
    if uk:
        return (f"Для {nets} спершу виберіть: {what}. Напишіть тут, і я {'опублікую' if publish else 'запланую'} пост."
                + (" Коментарі, Duet і Stitch будуть вимкнені, якщо не попросите їх увімкнути." if tiktok else ""))
    return (f"{nets} needs your choice first: {what}. Tell me here and I'll {'publish' if publish else 'schedule'} it."
            + (" Comments, Duet and Stitch stay off unless you ask for them." if tiktok else ""))


def refusal_line(state: Any, r: dict, uk: bool) -> str:
    """A refused (or unknown) result as one sentence, from its code."""
    # finalize imports this module: its wording helpers come in here.
    from app.agents.graph.schedule_finalize import (
        _RECONNECT, _day, _nets, _posts_named, _when, no_account_line,
    )

    code = r.get("code") or "failed"
    op = r.get("op")
    params = r.get("params") or {}
    when = _when(state, r.get("at"), uk)
    nets = _nets(state, r.get("connection_ids") or [])
    nxt = _when(state, r.get("next_allowed_at"), uk)
    n = r.get("board_n")
    if op == "delete" and params.get("preview") and code in _OFFER_REFUSALS:
        # The archive offer's click: each post it left by its start — the same line for two
        # posts was one line, naming neither. English only.
        return _OFFER_REFUSALS[code].format(post=f"Post {n}" if n else _quoted(params))
    if code in ("unknown_post", "post_not_found", "needs_post"):
        return ("Не знайшов цього поста — назвіть його номер на дошці або в календарі." if uk
                else "I couldn't find that post — tell me its number on the board or in your calendar.")
    if code == "schedule_not_allowed":
        return ("Цей застосунок не має права планувати пости — вони лишилися чернетками." if uk
                else "This app isn't allowed to schedule posts — it stays a draft.")
    if code == "drafts_only":
        return ("Цей чат створив AI-застосунок, тож тут я лише зберігаю чернетки — заплануйте чи опублікуйте "
                "їх у «Чернетках» або в календарі." if uk
                else "An AI app started this chat, so here I only save drafts — schedule or publish them "
                "from Drafts or the calendar.")
    if code == "needs_account" and (params.get("network") or params.get("every")):  # which one(s)
        return which_account_line(params, uk)
    if code == "needs_account" and not cached_connected_accounts(state) and connected_known(state):
        return no_account_line(state, uk)  # nothing to pick on the card: connect first
    if code == "needs_account":
        return ("У цього поста немає акаунта — скажіть, куди його надіслати, або позначте акаунт на картці." if uk
                else "This post has no account — tell me where it goes, or pick an account on its card.")
    if code == "unknown_account":
        # Any of the user's connected accounts may be named (``op_accounts.nameable_accounts``):
        # this one is not connected at all.
        return ("Цього акаунта немає серед підключених — підключіть його на сторінці «Канали»." if uk
                else "That account isn't one you have connected — connect it on the Channels page.")
    if code == "not_on_account":  # "cancel my Bluesky post" on an X-only post: nothing done
        on = _nets(state, params.get("on") or [])
        post = f"Post {n}" if n else (f"Your {when} post" if when else "That post")
        named = nets or "that account"
        return (f"{post} isn't scheduled on {named}" + (f" — it's on {on}." if on else ".") + " I left it as it is.")
    if code == "needs_time":
        # The posts it asks about (``merge_needs_time``), so a turn that timed some
        # of them says which still need one.
        asked = _posts_named(params.get("board_ns") or ([n] if n else []), uk)
        if uk:
            return f"На який час поставити {asked}? Назвіть день і час, наприклад «завтра о 9:30»." if asked else \
                "На який час? Назвіть день і час, наприклад «завтра о 9:30»."
        return (f'Which time for {asked}? Tell me the day and time, e.g. "tomorrow at 9:30".' if asked
                else 'Which time? Tell me the day and time, e.g. "tomorrow at 9:30".')
    if code == "too_soon":
        return ("Це надто скоро — оберіть час щонайменше за 2 хвилини від зараз." if uk
                else "That time is too soon — pick one at least 2 minutes from now.")
    if code == "too_far":
        return ("Це далі ніж 30 днів — я планую щонайбільше на 30 днів уперед. "
                "Збережіть чернетку й заплануйте ближче до часу." if uk
                else "That's more than 30 days ahead — I schedule up to 30 days out. "
                "Save it as a draft and schedule it closer to the time.")
    if code in ("posting_too_often", "daily_post_limit"):
        target = nets or ("цей акаунт" if uk else "this account")
        return (f"{target}: тоді вже забагато постів — найближчий дозволений час {nxt}." if uk
                else f"{target} can't take another post then — the next allowed time is {nxt}.")
    if code == "duplicate_content":
        return (f"Такий самий текст виходив надто недавно — змініть його або заплануйте після {nxt}." if uk
                else f"The same text went out too recently — change it or schedule it after {nxt}.")
    if code == "media_library_full":  # a copy's media has no room (studio_post_ops.duplicate)
        return "Your media library is full, so I couldn't copy that post — free some space in Media, then ask again."
    if code == "credit_limit":
        return credit_line(r, uk)
    if code == "trial_limit":
        return _trial_line()
    if code == "rate_limited":
        return ("Забагато дій із календарем за хвилину — спробуйте трохи згодом." if uk
                else "Too many calendar actions just now — try again in a minute.")
    if code == "preflight_failed":
        # The reason is in the preflight's issue codes (``publish/preflight.py``), never its words.
        issues = {str(i) for i in r.get("issues") or []}
        publish = op == "publish_now"
        if issues & _RECONNECT:
            if uk:
                verb = "опублікую" if publish else "запланую"
                return (f"Акаунт {nets} треба перепідключити на сторінці «Канали» — тоді я {verb} цей пост." if nets
                        else f"Цей акаунт треба перепідключити на сторінці «Канали» — тоді я {verb} цей пост.")
            verb = "publish" if publish else "schedule"
            return (f"Your {nets} account needs reconnecting on the Channels page — then I can {verb} this post." if nets
                    else f"That account needs reconnecting on the Channels page — then I can {verb} this post.")
        if "trial_limit" in issues:
            return _trial_line()
        if "credit_limit" in issues:
            return credit_line(r, uk)
        if n and "text_too_long" in issues:
            from app.agents.graph.pipeline.fit_offer import refused_line

            if line := refused_line(state, r, uk):  # split into parts there, or shortened
                return line
        if line := unset_settings_line(state, r, uk):
            return line
    if code == "preflight_failed" and not n and r.get("post_id"):
        return calendar_preflight_line(state, r, uk)
    if code == "preflight_failed" and op != "publish_now":
        return ("Цей пост не можна запланувати як є — відкрийте його в редакторі, щоб виправити." if uk
                else "This post can't be scheduled as it is — open it in the composer to fix it.")
    if code == "already_scheduled" and n:
        return (f"Пост {n} уже заплановано на {when}." if uk and when else
                f"Пост {n} уже заплановано." if uk else
                f"Post {n} is already scheduled for {when}." if when else f"Post {n} is already scheduled.")
    if code == "already_scheduled":
        return (f"Цей пост уже заплановано на {when}." if uk and when else
                "Цей пост уже заплановано." if uk else
                f"That post is already scheduled for {when}." if when else "That post is already scheduled.")
    if code == "post_status_changed":  # a generate_post request's post, scheduled or archived elsewhere meanwhile
        return f"{f'Post {n}' if n else 'That post'} is no longer a draft, so I left it as it is."
    if code == "not_scheduled" and n:
        return f"Пост {n} не заплановано." if uk else f"Post {n} isn't scheduled."
    if code == "not_scheduled":
        return "Цей пост не заплановано." if uk else "That post isn't scheduled."
    if code == "network_not_available":
        # A network in preview the user may not use (``registry.network_available``).
        return (f"{nets} ще недоступний для вашого акаунта." if uk and nets else
                "Ця мережа ще недоступна для вашого акаунта." if uk else
                f"{nets} isn't available to your account yet." if nets else
                "That network isn't available to your account yet.")
    if code == "account_not_found":  # a post's account disconnected since (``studio_actions.account_refusal``)
        post = f"post {n}" if n else "that post"
        return (f"One of {post}'s channels is no longer connected, so it doesn't go out there — "
                "take it off the post's card, or connect it again on the Channels page.")
    if code in ("not_found", "not_queued"):
        return ("Цього поста вже немає в календарі." if uk
                else "That post is no longer in your calendar.")
    if code == "needs_from_date":
        return ("З якого дня? Назвіть дату, наприклад «з 14 грудня»." if uk
                else 'From which day? Tell me the date, e.g. "from December 14".')
    if code == "no_slot_from" and params.get("to"):  # a window asked ("next week's free slots")
        since = _day(state, params.get("from"), uk, year=True)
        last = _day(state, (datetime.fromisoformat(params["to"]) - timedelta(seconds=1)).isoformat(), uk, year=True)
        return f"There's no free posting slot from {since} to {last} — give me a time or another week."
    if code == "no_slot_from":
        since = _day(state, params.get("from"), uk, year=True)
        return (f"Вільного слоту з {since} у межах 30 днів, на які я планую, немає — назвіть час." if uk
                else f"There's no free posting slot from {since} within the 30 days I schedule ahead "
                "— give me a time instead.")
    if code == "slots_off":
        # The account's posting slots are off: no queue there; ask for a time.
        # English only. The accounts by handle (``params.accounts``), else their networks.
        names = ", ".join(str(a) for a in params.get("accounts") or []) or nets
        target = f"for {names}" if names else "for that channel"
        return (f"Posting slots are off {target}, so there's no free slot to queue it in — "
                "tell me a time to schedule it, or I can publish it now.")
    if code == "conflict" and op == "schedule_next_slot":
        return ("Вільного слоту на найближчі 30 днів немає — назвіть час." if uk
                else "There's no free posting slot in the next 30 days — give me a time instead.")
    if code in ("save_failed", "draft_archived"):
        return ("Не вдалося зберегти цей пост як чернетку для цього акаунта." if uk
                else "I couldn't save that post as a draft for this account.")
    if code == "post_deleted":
        return ("Цей пост уже видалено, тож я нічого з ним не зробив." if uk
                else "That post was deleted, so I left it alone.")
    if code == "post_archived":
        return ("Цей пост в архіві, тож я нічого з ним не зробив." if uk
                else "That post is in the archive, so I left it alone.")
    if code == "published_stays":
        return ("Цей пост уже опубліковано — він лишається в мережі, звідти я його не видаляю." if uk
                else "That post is already published — it stays on the network; I can't delete it there.")
    if code == "board_only":
        return ("Цей пост ще ніде не збережено — він лише в цьому чаті. Скажіть «прибери його», "
                "щоб зняти його з дошки." if uk
                else "That post isn't saved anywhere yet — it's only in this chat. Say \"remove it\" "
                "to take it off the board.")
    if code == "draft_changed":  # changed elsewhere in the moment between its check and its send
        return "That post was being changed just then, so I left it as it is — ask me again."
    if code == "already_publishing" and op != "publish_now":  # a move or cancel of a row mid-publish
        return (f"Post {n} is publishing right now, so I can't move or cancel it." if n
                else "That post is publishing right now, so I can't move or cancel it.")
    if code == "already_publishing":
        return "Цей пост уже публікується." if uk else "That post is already being published."
    if code == "already_published":
        return ("Цей пост уже опубліковано в цьому акаунті. Щоб опублікувати його там ще раз, відкрийте його в "
                "редакторі й виберіть цей акаунт." if uk
                else "That post is already published on that account. To publish it there again, open it in the "
                "composer and pick that account.")
    if code == "outcome_unconfirmed":
        return ("Мережа не підтвердила, чи цей пост вийшов, тож він може вже бути в акаунті. Перевірте акаунт; "
                "якщо його там немає, опублікуйте його з редактора." if uk
                else "The platform never confirmed whether that post went out, so it may already be live. Check the "
                "account; if it isn't there, publish it from the composer.")
    if code == "partial_delivery":
        return ("Частина цього треду вже вийшла в цьому акаунті — натисніть «Надіслати решту» на його картці." if uk
                else "Part of this thread already went out on that account — press Retry the rest on its card.")
    if code == "preflight_failed" and op == "publish_now":  # a board post: its card opens the composer
        return ("Цей пост не можна опублікувати як є — відкрийте його в редакторі, щоб виправити." if uk
                else "This post can't be published as it is — open it in the composer to fix it.")
    if code == "publishing_now" and params.get("preview"):  # the archive offer's click names it
        return f"{_quoted(params)} is publishing right now, so it stays."
    if code == "publishing_now":
        return "Пост саме публікується, тож видалити його не можна." if uk else "It's publishing right now, so I can't delete it."
    if code in _ARCHIVE_CODES:
        return archive_line(state, r)
    if code in ("no_account", "no_x_account"):
        return no_account_line(state, uk)
    if code in _RECONNECT:
        return ("Цей акаунт треба перепідключити на сторінці «Канали»." if uk
                else "That account needs reconnecting on the Channels page.")
    if code == "already_saved":
        return "Цей пост уже в календарі." if uk else "That one is already in your calendar."
    if code == "too_many_ops" and params.get("skipped"):  # which board posts were left
        return f"I do up to {params.get('max') or 10} actions at once. {_skipped(params)}"
    if code == "too_many_ops":
        return ("Я виконую до 10 дій за раз — решту пропущено." if uk
                else "I do up to 10 actions at once — the rest were skipped.")
    if code == "in_past":
        return _past_line(state, r.get("at"))
    if code == "cancelled_many":  # merge_back_to_drafts
        named = _posts_named(params.get("board_ns") or [], False) or f"{params.get('count')} posts"
        return f"Cancelled {named} — they're back in your drafts."
    if code == "stopped":  # the Stop cut the plan short (schedule_ops.run_plan)
        return f"Stopped. {not_done_line(params)}".strip()
    if code == "already_set":  # a repeat move to the time it has
        return f"{f'Post {n}' if n else 'That post'} is already set for {_when(state, r.get('at'), False)}."
    if code == "reminder_only":
        return "That one is a reminder, not an auto-publish — re-time it in the Calendar."
    if code == "delivery_changed":
        return "That post changed while I was moving it — tell me the time again."
    if code == "invalid_argument":
        return "That change doesn't fit this post — open it in the Calendar to make it."
    if code == "conflict":
        return ("That post isn't queued any more — it may have just gone out. Check it in the Calendar."
                if op in ("move", "cancel") else "That post can't take that change now — check it in the Calendar.")
    if code == "retry_needs_reconnect":
        account = f" on {nets}" if nets else ""
        return (f'Post {n} failed{account} (account needs reconnecting) — reconnect it on Channels, '
                f'then say "retry post {n}".' if n else
                f"That post failed{account} (account needs reconnecting) — reconnect it on Channels, "
                "then ask me to retry it.")
    if code == "not_failed":
        return f"Post {n} hasn't failed — there's nothing to retry." if n else "That post hasn't failed — there's nothing to retry."
    if code == "failed_off_post":  # it failed only on accounts taken off the post since
        post, where = (f"Post {n}" if n else "That post"), nets or "an account"
        ask = f'"retry post {n}{f" on {nets}" if nets else ""}"' if n else f'"retry it{f" on {nets}" if nets else ""}"'
        return (f"{post} failed only on {where}, and it's no longer set to go there, so I didn't send it. "
                f"To send it there anyway, say {ask}.")
    if code == "delivery_superseded":  # a failure the account got later
        it, where = (f"Post {n}" if n else "That post"), (f" on {nets}" if nets else "")
        return f"{it} already went out{where} after that delivery failed — schedule it again to post it a second time."
    if code == "already_on_board":
        ask = change_ask(state)
        return f"That post is post {n} on the board{ask}." if n else f"That post is on the board already{ask}."
    return "Не вийшло — спробуйте ще раз." if uk else "That didn't work — try again."


#: The reply when the user's drafts are asked for and they have none (``error_code`` no_drafts).
NO_DRAFTS_LINE = "Your Drafts tab is empty — nothing left to schedule."


def no_drafts_line(summary: dict) -> str:
    """:data:`NO_DRAFTS_LINE`, and how many posts are already scheduled when the planner's list
    holds some (``summary["scheduled"]``): a repeat ask after every draft was queued."""
    n = int(summary.get("scheduled") or 0)
    if n <= 0:
        return NO_DRAFTS_LINE
    return f"{NO_DRAFTS_LINE} {n} {'post is' if n == 1 else 'posts are'} already scheduled — see the Calendar."

#: The most of a planner's own question a reply shows.
PLANNER_QUESTION_CHARS = 300


def planner_question(summary: dict) -> str:
    """The question the planner asked instead of planning (``SchedulePlan.error``, written
    for the user), when no fixed line answers its code — a refusal with a question never
    ends as the generic "I couldn't tell what to do"."""
    if summary.get("error_code") in ("needs_post", "post_not_found", "no_drafts", "nothing_to_schedule"):
        return ""
    return " ".join(str(summary.get("error") or "").split())[:PLANNER_QUESTION_CHARS]


def asks_user(summary: dict) -> bool:
    """Whether a turn that planned nothing replies with a question the next message answers,
    read from the plan's structured fields as the reply itself is (:func:`planner_question`,
    :func:`_nothing_line`): the which-post line (``needs_post`` with two or more board
    candidates) or the planner's own question (its ``error``, shown as the reply). A
    ``post_not_found``, a ``needs_post`` with fewer candidates (the same not-found line) or the
    generic "I couldn't tell what to do" asks nothing: its request is never quotable next
    turn, or a create after "I couldn't find that post" carried that turn's time and image
    ask."""
    if summary.get("error_code") == "needs_post":
        return bool(which_one_line([int(n) for n in summary.get("candidates") or []], False)
                    or calendar_which_line(summary))
    return bool(planner_question(summary))


#: The most calendar posts a "which one?" lists.
CHOICES_SHOWN = 8


def choice_list(summary: dict) -> str:
    """The calendar posts a day could mean (``calendar_choices``), one "- " line each, for two
    or more, else '' — carried verbatim in a model-written reply (post text inside)."""
    choices = [str(c) for c in summary.get("choices") or [] if c]
    if len(choices) < 2:
        return ""
    more = len(choices) - CHOICES_SHOWN
    tail = f"\n- …and {more} more" if more > 0 else ""
    return "\n".join(f"- {c}" for c in choices[:CHOICES_SHOWN]) + tail


def calendar_which_line(summary: dict) -> str:
    """"Which one do you mean?" with :func:`choice_list`, else ''."""
    listed = choice_list(summary)
    return f"Which one do you mean?\n\n{listed}\n\nSay its time or how it starts." if listed else ""


#: A calendar edit that changed nothing this turn, said by code when the model's reply is not used.
EDIT_NOT_MADE_LINE = "I haven't changed anything yet."
#: Its ask when code has no list of posts to show.
EDIT_WHICH_POST_LINE = "Which post should I change? Tell me its day and time, or how it starts."


def edit_not_made_text(summary: dict) -> str:
    """Code's reply for a calendar edit no op ran for, in place of the planner's own line (which may claim the change
    made): nothing changed, then "which one?" over the posts it can be, else a plain ask."""
    return f"{EDIT_NOT_MADE_LINE} {calendar_which_line(summary) or EDIT_WHICH_POST_LINE}"


def _nothing_line(summary: dict, uk: bool) -> str:
    code = summary.get("error_code")
    if code == "needs_post":
        # The board numbers the planner found the words fit (``schedule_targets``).
        asked = which_one_line([int(n) for n in summary.get("candidates") or []], uk) or calendar_which_line(summary)
        if asked:
            return asked
    if code == "no_drafts":  # "put my drafts into free slots" with an empty Drafts tab
        return no_drafts_line(summary)
    if code == "nothing_to_schedule":  # "schedule a post" with nothing here to schedule
        return NOTHING_TO_SCHEDULE_LINE_UK if uk else NOTHING_TO_SCHEDULE_LINE
    if code == "post_not_found" and str(summary.get("error") or "").strip():
        # The planner's own reason names what it looked for ("Nothing is scheduled on Sunday."):
        # said as the answer, never quotable next turn (asks_user stays False).
        return " ".join(str(summary["error"]).split())[:PLANNER_QUESTION_CHARS]
    if code in ("post_not_found", "needs_post"):
        return refusal_line({}, {"code": code}, uk)
    return ("Не зрозумів, що зробити в календарі — скажіть, наприклад, «заплануй пост 1 на завтра о 9»." if uk
            else 'I couldn\'t tell what to do in your calendar — say e.g. "schedule post 1 for tomorrow at 9".')


__all__ = ["EDIT_NOT_MADE_LINE", "archive_line", "asks_user", "calendar_preflight_line", "change_ask", "choice_list", "edit_not_made_text", "merge_archived", "merge_back_to_drafts", "past_proposal", "planner_question", "refusal_line"]
