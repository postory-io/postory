"""What a paid start answers while its image or video is being made ("…").

In an app that draws the ``generation`` card the card is the progress: it reads the generation itself and turns into the
picture or the player. So the start answers at once there (the card is drawn from the answer; a 22 s wait was 22 s of
nothing on screen), and its ``pending`` carries :data:`NOTE`, so the model ends its turn instead of calling the get
tool in a loop, one more card each time. A read still ``pending`` says the same (:data:`READ_NOTE`),
where a bare ``next`` named the same tool again. The card's own reads are in the call log too, every ~14 s with
``wait_s`` 12 (``generation.html``): they are no loop of the model's. Any other client keeps the wait and the plain
answer: there the model is the only one who can say it is done."""

from __future__ import annotations

from app.mcp import card_host

NOTE = (
    "The card above shows it being made and turns into the finished {kind} by itself. Say in one line that it is being "
    "made (usually {usual}) and end your turn. `{read}` only when the user asks about it or writes next, or when the "
    "next step they already asked for needs the file."
)

READ_NOTE = (
    "Still being made (usually {usual} in all). The card shows it and turns into the finished {kind} by itself, so do "
    "not call `{read}` again in this turn: say in one line that it is still being made and end your turn. Read it again "
    "when the user writes next. Only when a step they already asked for needs the file, keep reading."
)

PRICE_NOTE = (
    "The card above shows this price with a button that starts it: the user may press it or say yes here. Say the price "
    "in one line and end your turn, unless their ask already covers it (`note`): then start it now. When they write as if it is started or made, call `{tool}` with this "
    "`confirmation_token`: it answers what their press made, never a second charge."
)


def usual(seconds: int) -> str:
    return f"about {round(seconds / 5) * 5 or 5} s" if seconds < 50 else f"about {round(seconds / 60)} min"


def note(kind: str, read: str, usual_seconds: int) -> str:
    return NOTE.format(kind=kind, read=read, usual=usual(usual_seconds))


async def still_pending(body: dict, kind: str, read: str, usual_seconds: int) -> dict:
    """A read's answer: while ``pending`` where the card is drawn, with the note to end the turn."""
    if body.get("status") != "pending" or not await draws_card():
        return body
    return {**body, "card_note": READ_NOTE.format(kind=kind, read=read, usual=usual(usual_seconds))}


async def priced(tool: str, body: dict) -> dict:
    """A price's answer, with the card's button named where the card is drawn."""
    return {**body, "card_note": PRICE_NOTE.format(tool=tool)} if await draws_card() else body


async def draws_card() -> bool:
    return await card_host.tool_client_renders_cards() is True


__all__ = ["NOTE", "PRICE_NOTE", "READ_NOTE", "draws_card", "note", "priced", "still_pending", "usual"]
