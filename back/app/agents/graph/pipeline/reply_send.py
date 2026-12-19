"""The Send click of a ``reply_offer`` card: no router, no model.

``posts_entry_node`` routes a ``reply_send`` turn here, as it routes Publish now.
The click carries its card's ``offer_id`` (``TURN_OFFER_ID_KEY``) and the ticked
replies with their texts (``studio_replies.TURN_REPLIES_KEY``);
``studio_replies.confirm`` re-plans them and sends only when everything still
holds, else answers with a refreshed card. A typed "yes" never reaches this node:
it goes through the router to the consultant, which at most offers again.

The reply is one fixed line (en / uk, from the outcome's codes ), its
card bound to it by ``schedule_finalize.log_cards``. The turn bills no chat
credits (``mark_noop``): each reply sent is charged as a delivery.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

from google.adk.agents.context import Context
from google.adk.events import Event

from app.agents.graph.pipeline.usage_state import mark_noop
from app.agents.shared.constants import TURN_OFFER_ID_KEY

logger = logging.getLogger(__name__)

REPLY_SEND_ROUTE = "REPLY_SEND"

#: Why a click sent nothing (the refreshed card's ``code``): (en, uk).
_NOT_SENT = {
    "credit_limit": ("the balance doesn't cover all the ticked replies — get more credits with the button on the "
                     "card or untick some, then press Send again",
                     "балансу не вистачає на всі позначені відповіді — поповніть кредити кнопкою на картці або "
                     "зніміть частину галочок і натисніть «Надіслати» ще раз"),
    "trial_limit": ("your trial's posts on X are used up — start your plan with the button on the card to send more",
                    "пости пробного періоду в X вичерпано — щоб надіслати більше, запустіть план кнопкою на картці"),
    "daily_cap": ("this channel has reached its daily reply limit — try again later",
                  "цей канал досяг денного ліміту відповідей — спробуйте пізніше"),
    "too_long": ("a reply is longer than the network allows — shorten it on the card and press Send again",
                 "відповідь довша, ніж дозволяє мережа, — скоротіть її на картці й натисніть «Надіслати» ще раз"),
    "reconnect_required": ("this channel needs to be reconnected first — reconnect it in Channels, then "
                           "ask me to answer the comments again",
                           "цей канал треба спершу перепідключити — перепідключіть його в «Каналах» і "
                           "попросіть ще раз відповісти на коментарі"),
    "not_under_your_post": ("the chat answers only comments under your own posts",
                            "чат відповідає лише на коментарі під вашими власними постами"),
    "changed": ("the replies changed since the card was made — check the updated card and press Send again",
                "відповіді змінилися після створення картки — перевірте оновлену картку й натисніть "
                "«Надіслати» ще раз"),
}
_NOT_SENT_DEFAULT = ("check the updated card below and press Send again",
                     "перевірте оновлену картку нижче й натисніть «Надіслати» ще раз")


def _uk_replies(n: int) -> str:
    """"…" agreed with ``n`` (1, 2, 5)."""
    if n % 10 == 1 and n % 100 != 11:
        return "відповідь"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "відповіді"
    return "відповідей"


def covered_line(outcome: dict) -> Optional[str]:
    """A click the balance did not cover, with its numbers (``studio_replies._covered``): how
    many of the ticked replies it pays for and how to send those now ("send 10
    replies" got "doesn't cover all" with no number). English; the reply language translates it."""
    if outcome.get("code") != "refreshed" or outcome.get("reason") != "credit_limit" or "covers" not in outcome:
        return None
    ticked, covers = int(outcome.get("ticked") or 0), int(outcome.get("covers") or 0)
    if covers <= 0:
        return "Nothing was sent: your balance doesn't cover a single reply — buy credits, then press Send again."
    replies = "reply" if covers == 1 else "replies"
    # The refreshed card ticks only the first ``covers``: no untick asked of the user.
    return (f"Nothing was sent: your balance covers {covers} of the {ticked} ticked replies. "
            f"The card below now ticks {covers} — press Send to send those {covers} {replies} now, "
            f"or buy credits for all {ticked}.")


def reply_line(outcome: dict, uk: bool) -> str:
    """The turn's one line, from ``studio_replies.confirm``'s structured outcome."""
    i = 1 if uk else 0
    code = outcome.get("code")
    covered = covered_line(outcome)
    if covered:
        return covered
    if code == "offer_expired":
        return ("Ця картка діяла 10 хвилин і вже застаріла — попросіть ще раз відповісти на коментарі." if uk
                else "That card lasted 10 minutes and has expired — ask me again to answer the comments.")
    if code == "offer_spent":
        return ("Ця картка вже не діє — попросіть ще раз відповісти на коментарі." if uk
                else "That card is no longer active — ask me again to answer the comments.")
    if code == "refreshed":
        why = _NOT_SENT.get(str(outcome.get("reason") or ""), _NOT_SENT_DEFAULT)[i]
        return f"Нічого не надіслано: {why}." if uk else f"Nothing was sent: {why}."
    account = outcome.get("account") or ""
    sent, queued, failed = (int(outcome.get(k) or 0) for k in ("sent", "queued", "failed"))
    total = sent + queued
    if not total:
        return ("Не вдалося надіслати відповіді — подробиці на картці нижче." if uk
                else "The replies could not be sent — the details are on the card below.")
    if uk:
        line = (f"Надсилаю відповідь у {account} — статус нижче." if total == 1 else
                f"Надсилаю {total} {_uk_replies(total)} у {account}: перша зараз, решта щонайменше з інтервалом у "
                "хвилину. Статус нижче.")
    else:
        line = (f"Sending your reply on {account} — the status is below." if total == 1 else
                f"Sending {total} replies on {account}: the first now, the rest at least a minute apart. "
                "The status is below.")
    if failed:
        line += (f" {failed} не вдалося надіслати — див. картку." if uk else f" {failed} could not go — see the card.")
    return line


def confirm_click(user_id: str, offers: Any, offer_id: Optional[str], selected: list) -> dict:
    """``studio_replies.confirm`` for the user (worker thread)."""
    import uuid as uuid_mod

    from app.database import SessionLocal
    from app.models.user import User
    from app.services import studio_replies

    db = SessionLocal()
    try:
        user = db.get(User, uuid_mod.UUID(str(user_id)))
        if user is None:
            return {"code": "offer_spent", "cards": [studio_replies.failure_card("offer_spent", offer_id)],
                    "offers": offers or {}}
        return studio_replies.confirm(db, user, offers, offer_id, selected)
    finally:
        db.close()


async def reply_send_node(ctx: Context, node_input: Any):
    """The Send click: send exactly the ticked replies of its own card, re-checked."""
    from app.agents.graph.schedule_finalize import log_cards, reply_uk
    from app.agents.graph.reply_language import localize_reply
    from app.services.studio_replies import REPLY_OFFER_KEY, TURN_REPLIES_KEY

    state = ctx.state
    mark_noop(state)
    user_id = state.get("_user_id")
    offer_id = state.get(TURN_OFFER_ID_KEY)
    outcome = await asyncio.to_thread(
        confirm_click, user_id, state.get(REPLY_OFFER_KEY), offer_id, list(state.get(TURN_REPLIES_KEY) or []),
    ) if user_id else {"code": "offer_spent", "cards": [], "offers": state.get(REPLY_OFFER_KEY) or {}}
    state[REPLY_OFFER_KEY] = outcome.get("offers") or {}
    log_cards(state, [c for c in outcome.get("cards") or [] if c])
    # A refreshed card is the reply's live card: the next turn's Recreate redrafts it.
    from app.agents.graph.pipeline import reply_redraft

    reply_redraft.record(state, [c for c in outcome.get("cards") or [] if c and c.get("kind") == "reply_offer"])
    logger.info("[GRAPH:replies] send click %s %s", outcome.get("code"), outcome.get("reason"))
    uk = reply_uk(state)
    text = reply_line(outcome, uk)
    if uk and not covered_line(outcome):
        # Fixed Ukrainian: carried through verbatim, never re-translated.
        yield Event(message=await localize_reply(state, "[[REPLIES]]", {"[[REPLIES]]": text}))
        return
    yield Event(message=await localize_reply(state, text))


__all__ = ["REPLY_SEND_ROUTE", "confirm_click", "covered_line", "reply_line", "reply_send_node"]
