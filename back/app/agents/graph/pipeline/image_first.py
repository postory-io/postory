"""An image asked for together with a save or a schedule: drawn first, then the post saved.

"Add an AI image of a calendar icon to this post, then save it as a draft" is MANAGE
(a save to drafts outranks an image in the router's priority rules), and "add an image
and schedule it for 9" is SCHEDULE. The router says the command also asks for an image
in its own fields (``image_requested`` with the ask's words in ``image_quote``):
func:`start` keeps the branch to run after, the turn goes through the IMAGE
branch's planner and draw (``image_planner.image_offers_node``) with the picture held
on the post, then on to that branch — so the saved draft or scheduled post carries the
image (the save copies the post's shadow media). The image lines, already in the reply
language, lead that branch's reply (:func:`with_image_text`); the image ledger charges
the image as on any IMAGE turn.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)

#: The branch ("MANAGE" / "SCHEDULE") the IMAGE branch hands the turn on to, this turn only.
IMAGE_FIRST_KEY = "_turn_image_first"
#: What came of the images, in the reply language: leads that branch's reply.
IMAGE_FIRST_TEXT_KEY = "_turn_image_first_text"
#: The reply's placeholder for that text (never translated again).
IMAGE_SLOT = "[[FIRST_IMAGES]]"
#: The branches an image may come first in.
THEN_BRANCHES = ("MANAGE", "SCHEDULE")
#: Why an image the router read in this command was not drawn ("no_post" / "unproven"), this
#: turn only: the reply says so in one line (:func:`skipped_line`), never a silent save.
IMAGE_SKIPPED_KEY = "_turn_image_skipped"
#: The requests an image was drawn first for — this turn's message and the asked one it answered
#: (kept across turns): a next turn answering the
#: question that turn ended on ("which account?") never draws it again from that request.
DRAWN_FOR_KEY = "_image_first_drawn_for"


def start(state: Any, intent: str, node_input: Any) -> bool:
    """Whether this turn draws its image before ``intent``'s save or schedule: the router's
    ``image_requested`` with an ``image_quote`` whose words are this turn's — or the request
    the last turn asked about, unless its image was drawn then (so a field the model set by
    mistake never buys an image) — and a post on the board for the picture and the save (with
    none, an image would go only to the chat, charged, beside "I couldn't find that post": the
    turn takes its branch's own path). Sets or clears :data:`IMAGE_FIRST_KEY`; an image asked
    with words and not drawn sets :data:`IMAGE_SKIPPED_KEY` for the reply's line."""
    from app.agents.graph.pipeline.image_offer_card import board
    from app.agents.graph.route_decision import _as_dict, parse_route_flag
    from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY, words_in_order_this_turn

    state[IMAGE_FIRST_KEY] = None
    state[IMAGE_FIRST_TEXT_KEY] = None
    state[IMAGE_SKIPPED_KEY] = None
    if intent not in THEN_BRANCHES or not parse_route_flag(node_input, "image_requested"):
        return False
    quote = _as_dict(node_input).get("image_quote")
    quote = quote.strip() if isinstance(quote, str) else ""
    if not board(state):
        logger.info("[GRAPH] image first: no post on the board — nothing drawn, %s runs alone", intent)
        state[IMAGE_SKIPPED_KEY] = "no_post" if quote else None
        return False
    asked = state.get(ASKED_REQUEST_KEY)
    asked_ok = bool(asked) and asked not in (state.get(DRAWN_FOR_KEY) or [])
    if not quote or not words_in_order_this_turn(state, quote, asked_ok=asked_ok):
        logger.info("[GRAPH] image first: image_requested without this turn's quote %r — not drawn", quote)
        state[IMAGE_SKIPPED_KEY] = "unproven" if quote else None
        return False
    state[IMAGE_FIRST_KEY] = intent
    state[DRAWN_FOR_KEY] = [text for text in (state.get("_turn_message"), asked) if text]
    return True


#: The reply's line for an image asked and not drawn, by :data:`IMAGE_SKIPPED_KEY`.
SKIPPED_LINES = {
    "no_post": "I didn't make an image: there's no post in this chat to put it on.",
    "unproven": "I didn't make an image this time — ask for it in its own message and I'll draw it.",
}


def skipped_line(state: Any) -> str:
    """One line for an image this command asked for and code did not draw, or ""."""
    return SKIPPED_LINES.get(str(state.get(IMAGE_SKIPPED_KEY) or ""), "")


def then_branch(state: Any) -> Optional[str]:
    """The branch this turn's image comes before, or None (a plain IMAGE turn)."""
    value = state.get(IMAGE_FIRST_KEY)
    return value if value in THEN_BRANCHES else None


def keep_text(state: Any, text: str) -> None:
    """What came of the images (localized), for the next branch's reply."""
    state[IMAGE_FIRST_TEXT_KEY] = text or None


def planner_line(state: Any) -> str:
    """The save or schedule planner's line when the image came first this turn, else "": the
    message's image ask is done, never a failure of its plan (the manage planner said
    "I can't add an AI image here" beside the save)."""
    from app.agents.graph.pipeline import edit_first

    line = ""
    if skipped_line(state) or edit_first.skipped_line(state):
        line += ("THIS MESSAGE ALSO ASKS FOR AN IMAGE OR A TEXT CHANGE THAT CODE DID NOT MAKE: the reply says so. "
                 "Plan only the rest of the message; never an error or a question about it.\n\n")
    if then_branch(state) is not None:
        line += ("THE IMAGE THIS MESSAGE ASKS FOR IS ALREADY HANDLED: code made it before this step (it is on "
                 "the post now, or the reply says why not). Plan only the rest of the message; never an error "
                 "or a question about the image.\n\n")
    if edit_first.then_branch(state) is not None:
        line += ("THE TEXT CHANGE THIS MESSAGE ASKS FOR IS ALREADY DONE: code made it before this step (the "
                 "post shows the new text). Plan only the rest of the message; never an error or a question "
                 "about the text change.\n\n")
    if isinstance(state.get(edit_first.EDIT_AFTER_KEY), dict):
        line += ("THIS MESSAGE ASKS TO CHANGE THE TEXT OF A CALENDAR POST: plan the open of that post (action "
                 "open) and nothing for the text change — code makes it once the post is on the board.\n\n")
    if state.get(edit_first.NOT_DONE_KEY):
        line += ("THIS MESSAGE ALSO ASKS TO WRITE A NEW POST: code answers that part. Plan only the rest; never "
                 "an error or a question about it.\n\n")
    return line


def with_image_text(state: Any, message: str, verbatim: Optional[dict] = None) -> tuple[str, Optional[dict]]:
    """``message`` led by the image text as a verbatim slot (it is in the reply language
    already), and the ``verbatim`` map with it; both as given when no image came first."""
    from app.agents.graph.pipeline import edit_first

    # A request this turn did not do ("…and write one about coffee"), an image or a text change it
    # asked for and code did not make: said after the reply.
    tail = "\n".join(line for line in (skipped_line(state), edit_first.skipped_line(state),
                                         edit_first.not_done_line(state)) if line)
    if tail:
        message = f"{message}\n\n{tail}" if message and message.strip() else tail
    text = state.get(IMAGE_FIRST_TEXT_KEY)
    if not isinstance(text, str) or not text.strip():
        return message, verbatim
    out = {**(verbatim or {}), IMAGE_SLOT: text}
    return (f"{IMAGE_SLOT}\n\n{message}" if message and message.strip() else IMAGE_SLOT), out


__all__ = ["DRAWN_FOR_KEY", "IMAGE_FIRST_KEY", "IMAGE_FIRST_TEXT_KEY", "IMAGE_SKIPPED_KEY", "IMAGE_SLOT", "keep_text",
           "planner_line", "skipped_line", "start", "then_branch", "with_image_text"]
