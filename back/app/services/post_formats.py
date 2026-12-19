"""The chat's post formats: one frozen card per format, and the one place a format is read.

A card holds all a format is: what the user sees (``name``, ``description``), what the writer is told
(``instruction``) and what code holds it to (``max_chars``, ``is_thread``, ``list_style``). Adding a format is
adding a card. Every reader — a new chat, a message, the agent's prompts and limits, MCP and
``/api/v1``, ``/api/references`` — resolves its card by slug (:func:`resolve_format`, :func:`chat_format`); a
name or description a client or an old row carries is never trusted, and a slug with no card is no format.

Not ``post_format`` (the formatter of a written text), nor a network's post type
(``networks.base.PostType``: reel, story, carousel).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Optional


@dataclass(frozen=True)
class PostFormatCard:
    #: The id ``/api/references`` has always answered for this format (its row's in the dropped ``post_types`` table).
    id: int
    slug: str
    name: str
    #: What the user reads in the format menu.
    description: str
    #: What the writer is told.
    instruction: str
    #: The most characters a post of it may have; None: the network and the user's length alone decide.
    max_chars: Optional[int] = None
    is_thread: bool = False
    #: The markers its list lines may open with; "": not a list.
    list_style: str = ""

    def option(self) -> dict[str, str]:
        """The card as a chat stores it and the app reads it (``DropdownOption``)."""
        return {"slug": self.slug, "name": self.name, "description": self.description}


#: The registry, in the menu's order.
POST_FORMATS: tuple[PostFormatCard, ...] = (
    PostFormatCard(
        id=4, slug="one_liner", name="One-Liner",
        description="One sentence, up to 150 characters.",
        instruction="Exactly one sentence that stands on its own: no second sentence, no list, no line break.",
        max_chars=150,
    ),
    PostFormatCard(
        id=5, slug="thread", name="Thread",
        description="Connected posts that unfold a story or argument.",
        instruction="Connected parts that read as one piece, each adding its own point. A part ends where its "
                    "point does: none has to tease the next one.",
        is_thread=True,
    ),
    PostFormatCard(
        id=6, slug="listicle", name="Listicle",
        description="A list of tips, facts or insights.",
        instruction="A list: separate items, each on its own line and opening with its marker, `1.` where the "
                    "items are numbered or ranked, else `-`. At most a line or two around the list.",
        list_style="`1.` or `-`",
    ),
)

_BY_SLUG = {card.slug: card for card in POST_FORMATS}
#: Slugs older chats stored for a card.
_LEGACY_SLUGS = {"oneliner": "one_liner"}
#: The state keys a chat's format was stored under, newest first.
STATE_KEYS = ("post_type", "post_format", "size")


def resolve_format(value: Any) -> Optional[PostFormatCard]:
    """The card ``value`` names: a slug, or a stored or sent option (a dict or an object with ``slug``).
    None for no value, another shape or a slug with no card (a removed format is no format)."""
    if isinstance(value, Mapping):
        value = value.get("slug")
    elif not isinstance(value, str):
        value = getattr(value, "slug", None)
    if not isinstance(value, str):
        return None
    slug = value.strip()
    return _BY_SLUG.get(_LEGACY_SLUGS.get(slug, slug))


def format_option(value: Any) -> Optional[dict[str, str]]:
    """The option stored for what a client sent or a row holds: its card's own words, None for no format."""
    card = resolve_format(value)
    return card.option() if card else None


def stored_format(state: Any) -> Optional[PostFormatCard]:
    """The format a chat is set to, its older state keys read too; None for none or a removed one. A bare
    string an old chat stored was never a format (it made no thread and no limit)."""
    value = next((state.get(key) for key in STATE_KEYS if state.get(key)), None)
    return resolve_format(value) if isinstance(value, Mapping) else None


def chat_format(state: Any) -> Optional[PostFormatCard]:
    """The format new posts take: a ``generate_post`` request's field, else the one the running chat action's words name
    ("no format" is none, its older keys unread too), else the chat's (:func:`stored_format`)."""
    from app.agents.action_settings import action_post_type
    from app.agents.generation_turn import field_of

    if field := field_of(state, "post_type"):
        return resolve_format(field)
    if named := action_post_type(state):
        return resolve_format(named)
    return stored_format(state)


def fitting_limit(card: Optional[PostFormatCard], lengths: list[int]) -> Optional[int]:
    """The card's limit for an EDIT of a text of these part lengths: only one post that already keeps it — an
    edit never cuts a longer text down to the format chosen in the composer, nor a thread's parts."""
    if card is None or card.max_chars is None or len(lengths) != 1 or lengths[0] > card.max_chars:
        return None
    return card.max_chars


__all__ = [
    "POST_FORMATS", "STATE_KEYS", "PostFormatCard", "chat_format", "fitting_limit", "format_option", "resolve_format",
    "stored_format",
]
