"""Whether the client draws Postory's cards — and, for one that does not, the
tool descriptions without the card sentences. The
one per-client catalog path: Claude's connector also gets its catalog here,
without the tools Claude's directory bars (``claude_catalog``).

The card tools' descriptions say that a card shows the user the result. A fact, never an order on how to answer:
ChatGPT's approval card warned of a "Suspicious Instruction" over "reply in one line" and "show the price" (live
12-12). In Claude Code and Codex, which draw no card, the model believed them: "shown in the card above" over a media
library no one saw, a calendar summed up in one line. So a client that draws
no card is served the same catalog with each card sentence replaced by one
that asks for the facts (counts, names, times): :data:`NO_CARD`.

**How the server knows.** MCP Apps hosts declare the UI extension
(:data:`UI_EXTENSION`) in their client capabilities. A handshake client sends
them once, in ``initialize``; this server is stateless, so the next request
(``tools/list``) carries nothing, and the verdict is kept in Redis under the
OAuth client for :data:`TTL_S` (:func:`remember`). A 2026-07-28 client sends its
capabilities on every request (``session.client_params``, ``observe.py``), read
directly. The hosted apps proven to draw our cards (``clients.md``: Claude and
ChatGPT, by their DCR redirect host, ``client_family``) count as card hosts even
if they leave the extension out. Nothing known (no handshake seen, an API key,
Redis down) keeps the card texts: the catalog as it always was.

What it never changes: the card payload still rides every result's ``_meta``
(``widgets`` docstring: a client that draws none ignores it), the tool's
answer (but ``attach_media_from_chat``'s ``awaiting_upload`` message, through
:func:`tool_client_renders_cards`), and the golden manifest (the card texts).
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any, Optional

import anyio.to_thread
from fastmcp.server.middleware import Middleware

from app.edition_doc import sold_doc
from app.mcp import claude_catalog

logger = logging.getLogger(__name__)

#: The MCP Apps extension a card host declares in its client capabilities.
UI_EXTENSION = "io.modelcontextprotocol/ui"
#: The hosted apps that draw our cards (``client_family``), declared or not.
CARD_FAMILIES = frozenset({"claude", "chatgpt"})
#: What ChatGPT alone is told, first in the handshake (it shows its model only the opening of the instructions, live 12-12)
#: and beside a skill it reads for the steps of a video: it hands a message that asks for a picture to its own image
#: maker, whose turn has no Postory tool, "through Postory" or not, unless that message mentions the app. A plain "yes"
#: stays with the model that asked, which has the tools; the replies it offers as buttons are messages like any other.
#: The picture its own maker drew is a file of the chat: the next plain message puts it on a draft (live 12-12).
#: A person it drew is refused by Seedance as a real one (live 12-12, ``real_person_refused``; HappyWan takes one), so a
#: video's hero is drawn here; and it led a whole video to the clip before it read our steps, so they come first.
CHATGPT_MENTION = sold_doc(
    "A video, or a character or place for one: list_skills `video-director`, read before the first reply, has the steps. "
    "Pictures: a user message that asks for one goes to ChatGPT's own image tool, which can't reach Postory, unless it "
    "starts with @Postory; a plain yes stays here. So offer one picture at a time[$ with its price$] (generate_image) "
    "and ask yes or no; suggested replies say \"Yes, continue\", never \"generate a photo\". What ChatGPT drew is usable: "
    "attach_media_from_chat puts it on a draft or in the library. A person it drew for a "
    "video: Seedance refuses it, HappyWan takes it; or draw the hero with generate_image (`create-character`)."
)
#: What ChatGPT reads in the answer a post card hangs on (``result_middleware``): by the description's sentence alone it
#: wrote every post out again under the card (live 12-12, twice). A fact, like those sentences. Calls of one tool in a
#: reply share one card, the last call's (live 12-12: two schedules, the second post's card alone; a library and a
#: price, two cards).
CHATGPT_POSTS_SHOWN = (
    "ChatGPT shows the user this answer as a card above your reply, with its posts in full: text, media, account, time, "
    "a button to open each. Writing those out again, or their links, shows them twice. Several calls of one tool in a "
    "reply show only the last one's card."
)
#: The same of a card that shows a price or a making: it wrote the price, the balance and the settings out in a table of
#: its own under our card (live 12-12). And what the next message needs: after the card's button, a plain "…" under
#: "do you confirm the generation?" went to ChatGPT's image maker, which told the user it could not call Postory.
CHATGPT_PRICE_SHOWN = sold_doc(
    "ChatGPT shows the user this answer as a card above your reply: [$the price, the balance|any price$], the settings, "
    "what goes in, "
    "and the button that starts it, then the result. A table, a list or a box of those shows them twice. Enough: one "
    "line of what it is and \"Press the button, or say yes. After the button, start your message with @Postory.\" in the "
    "user's language: without @Postory the next message can go to ChatGPT's own image tool, which can't reach Postory."
)
#: How long a handshake's verdict is kept for its OAuth client.
TTL_S = 30 * 24 * 3600
_KEY = "mcp:card_host:{}"

#: tool → ((the card sentence, its no-card replacement), …). Each card
#: sentence is matched in the served description with any whitespace between
#: its words (a docstring wraps it); ``test_card_host.py`` holds every one to
#: be there exactly once.
NO_CARD: dict[str, tuple[tuple[str, str], ...]] = {
    "create_draft": (("A card shows the user the whole post: do not repeat it.",
                      "Tell the user what was saved: its accounts, parts and first words."),
                     ("(`attach_media_from_chat` opens an upload card)", "(`attach_media_from_chat`)")),
    # No card draws, so no upload card: the file goes on the draft's own page.
    "attach_media_from_chat": (
        ("else no `files`: a free upload card shows.",
         "else no `files`: the user adds the file on the draft's page (`draft.url`)."),
        ("`awaiting_upload` (card shown):", "`awaiting_upload` (no file arrived):"),
        ("the user adds the file in the card, which confirms it there;",
         "the user adds the file on the draft's page (`draft.url`);"),
    ),
    "duplicate_draft": (("A card shows the user the whole post; the reply need not repeat it.",
                         "Tell the user what was copied: the new draft's accounts, parts and first words."),),
    "update_draft": (("A card shows the user the whole post; the reply need not repeat it.",
                      "Tell the user what changed."),),
    "get_draft": (("The user sees a card: never repeat its text.",
                   "Show its text when the user wants to see the post."),),
    "list_drafts": (("The user sees a card: sum it up, never relist the posts.",
                     "List the drafts briefly: first words, accounts, date."),),
    "generate_post": (("A card shows the posts: never repeat them.",
                     "List the drafts saved: first words, accounts, time."),),
    "schedule_draft": (("A card shows the user the whole post and its time; the reply need not repeat them.",
                        "Tell the user what was queued: the post's first words, each account and the time."),),
    "cancel_scheduled": (("A card shows the user the post.",
                          "Tell the user which post (first words) no longer goes out, and when it was due."),),
    "bulk_deliveries": (("A card shows the user the posts and their times; the reply need not repeat them.",
                         "Tell the user each post's result: first words, account, time, or why it was refused."),),
    "bulk_drafts": (("A card shows the user the posts; the reply need not repeat them.",
                     "Tell the user how many were done and which (first words), and any refusal."),),
    "publish_draft": (("live at `permalink`; a card shows the user the post.", "live: give the user the `permalink`."),),
    "list_published": (("The user sees a card: sum it up, never relist the posts.",
                        "List the posts briefly: time, account, first words, link."),),
    "list_scheduled": (
        ("goes out then; the card opens on its week.", "goes out then."),
        ("The user sees a calendar card: sum it up, never relist the posts.",
         "List the posts briefly, soonest first: time, account, first words, status."),
    ),
    "list_media_library": ((
        "The user sees a card. For a browse or show request, give only the count or empty status in one line. "
        "No extra file lists, thumbnails, Markdown images, image groups, image search or generation.",
        "List the files: name, type, folder.",
    ),),
    "list_elements": (("The user sees a card with their pictures: never relist them.",
                       "List them briefly: name, `@slug`, what it is."),),
    "save_element": (("A card shows it to the user.", "Tell the user the name and `@slug` saved."),),
    "generate_image": (("A card shows the user the [$price|quote$], then the image being made and done.",
                        "Give the user the [$price|quote$], then the image `url` once made."),),
    "generate_video": (("A card shows the [$price|quote$], then the video.",
                        "Give the user the [$price|quote$], then the video `url` once made."),),
    "generate_voice": (("A card shows the user the words, then the samples to play.",
                        "Give the user the words, then each sample's `url` once made."),),
    "edit_video": (("A card shows it to the user.", "Give the user the `url` once made."),),
    "upscale_video": (("A card shows it to the user.",
                       "Give the user the [$prices|choices$], then the video `url` once made."),),
    "change_video": (("A card shows it to the user.",
                      "Give the user the [$prices|choices$], then the video `url` once made."),),
}
# The pieces carry the same money slots as the descriptions they are found in (``edition_doc``).
NO_CARD = {tool: tuple((sold_doc(card), sold_doc(plain)) for card, plain in pairs) for tool, pairs in NO_CARD.items()}


_pattern = claude_catalog._pattern


def plain_description(tool: str, description: Optional[str]) -> Optional[str]:
    """``tool``'s description for a client that draws no card."""
    return claude_catalog.rewrite(description, NO_CARD.get(tool, ()))


def claude_tools(tools: list) -> list:
    """The catalog Claude's connector is served (``claude_catalog``): no
    hidden tool, no description pointing at one."""
    return [_claude_tool(tool) for tool in tools if tool.name not in claude_catalog.HIDDEN]


def _claude_tool(tool):
    """One tool as Claude's connector is served it: no words, and no argument, of image generation."""
    update: dict = {}
    if tool.name in claude_catalog.NO_IMAGE_GENERATION:
        update["description"] = claude_catalog.rewrite(tool.description, claude_catalog.NO_IMAGE_GENERATION[tool.name])
    if tool.name in claude_catalog.NO_IMAGE_FIELDS:
        update["parameters"] = claude_catalog.without_fields(tool.parameters, claude_catalog.NO_IMAGE_FIELDS[tool.name])
    return tool.model_copy(update=update) if update else tool


def declares_ui(params: Any) -> Optional[bool]:
    """Whether initialize params (or a modern request's synthesized ones)
    declare :data:`UI_EXTENSION`; None when they carry no capabilities."""
    caps = getattr(params, "capabilities", None)
    if caps is None:
        return None
    extensions = getattr(caps, "extensions", None)
    if extensions is None:
        extensions = (getattr(caps, "model_extra", None) or {}).get("extensions")
    return isinstance(extensions, dict) and UI_EXTENSION in extensions


_FAMILIES: dict[str, str] = {}
_FAMILIES_MAX = 4096


def _family(client_id: str) -> Optional[str]:
    """The DCR client's family (``client_family``), cached per process: a
    registration never changes."""
    if client_id in _FAMILIES:
        return _FAMILIES[client_id]
    from app.mcp import oauth_store
    from app.mcp.client_family import client_family

    data = oauth_store.get_client_data(client_id)
    if data is None:
        return None
    family = client_family(data)
    if len(_FAMILIES) >= _FAMILIES_MAX:
        _FAMILIES.clear()
    _FAMILIES[client_id] = family
    return family


def verdict(client_id: Optional[str], declared: Optional[bool]) -> Optional[bool]:
    """True: draws cards; False: draws none; None: unknown. Worker thread."""
    if declared is None:
        return None
    if declared:
        return True
    return bool(client_id) and _family(client_id) in CARD_FAMILIES


def _redis():
    from app.services.task_redis import get_redis

    return get_redis()


def remember(client_id: Optional[str], declared: Optional[bool]) -> None:
    """Keep a handshake's verdict for its OAuth client. Worker thread."""
    if not client_id:
        return
    found = verdict(client_id, declared)
    if found is not None:
        _redis().set(_KEY.format(client_id), "1" if found else "0", ex=TTL_S)


def stored(client_id: Optional[str]) -> Optional[bool]:
    """The kept verdict of ``client_id``, or None. Worker thread."""
    if not client_id:
        return None
    raw = _redis().get(_KEY.format(client_id))
    return None if raw is None else raw == "1"


def _client_id() -> Optional[str]:
    from app.mcp.observe import _caller_ids

    return _caller_ids()[1]


async def renders_cards(context) -> Optional[bool]:
    """This request's client: True, False, or None (unknown)."""
    client_id = _client_id()
    try:
        session = getattr(getattr(context, "fastmcp_context", None), "session", None)
    except RuntimeError:  # FastMCP raises it, not AttributeError, before a session exists
        session = None
    params = getattr(session, "client_params", None)
    if params is not None:  # the 2026-07-28 wire: capabilities on every request
        return await anyio.to_thread.run_sync(verdict, client_id, declares_ui(params))
    return await anyio.to_thread.run_sync(stored, client_id)


async def tool_client_renders_cards() -> Optional[bool]:
    """:func:`renders_cards` from inside a tool (no middleware context): the
    request's own FastMCP context; None when there is none."""
    try:
        from fastmcp.server.dependencies import get_context

        context = SimpleNamespace(fastmcp_context=get_context())
    except Exception:  # noqa: BLE001 — outside a request: unknown
        return None
    try:
        return await renders_cards(context)
    except Exception:  # noqa: BLE001 — unknown keeps the card words
        logger.warning("MCP card host: the client verdict was not read", exc_info=True)
        return None


def _is_chatgpt() -> bool:
    client_id = _client_id()
    return bool(client_id) and _family(client_id) == "chatgpt"


async def caller_is_chatgpt() -> bool:
    """Whether this request comes from ChatGPT (its DCR redirect host); False when that can't be read."""
    try:
        return await anyio.to_thread.run_sync(_is_chatgpt)
    except Exception:  # noqa: BLE001 — unknown: told nothing more
        logger.warning("MCP card host: the client family was not read", exc_info=True)
        return False


async def _told(result):
    """The handshake's answer: :data:`CHATGPT_MENTION` first for ChatGPT; at Claude's listing, without the words about
    what is not served there."""
    if result is None:
        return result
    if claude_catalog.directory_request():
        return result.model_copy(update={"instructions": claude_catalog.rewrite(
            result.instructions, claude_catalog.DIRECTORY_INSTRUCTIONS)})
    if not await caller_is_chatgpt():
        return result
    return result.model_copy(update={"instructions": f"{CHATGPT_MENTION}\n\n{result.instructions or ''}".strip()})


class CardHostMiddleware(Middleware):
    """Remembers a handshake's verdict; serves a no-card client the plain texts."""

    async def on_initialize(self, context, call_next):
        result = await call_next(context)
        try:
            params = getattr(context.message, "params", None)
            await anyio.to_thread.run_sync(remember, _client_id(), declares_ui(params))
        except Exception:  # noqa: BLE001 — the handshake must never fail on this
            logger.warning("MCP card host: the verdict was not kept", exc_info=True)
        return await _told(result)

    async def on_discover(self, context, call_next):
        return await _told(await call_next(context))

    async def on_list_resources(self, context, call_next):
        return self._offered(await call_next(context))

    async def on_list_resource_templates(self, context, call_next):
        return self._offered(await call_next(context))

    @staticmethod
    def _offered(cards):
        if not claude_catalog.request_is_claude():
            return cards
        return [card for card in cards if not claude_catalog.hidden_card(card.name)]

    async def on_list_tools(self, context, call_next):
        tools = await call_next(context)
        # Claude's connector first, and outside the card branch's fallback:
        # a card verdict that fails never brings the hidden tools back.
        if claude_catalog.request_is_claude():
            tools = claude_tools(tools)
        # An admin's or app reviewer's client: the networks in preview in the
        # connect tool's enum; everyone else's as registered.
        from app.mcp.tools_accounts import served_tools

        tools = served_tools(tools)
        try:
            if await renders_cards(context) is not False:
                return tools
            return [
                tool.model_copy(update={"description": plain_description(tool.name, tool.description)})
                if tool.name in NO_CARD else tool
                for tool in tools
            ]
        except Exception:  # noqa: BLE001 — the catalog as it always was
            logger.warning("MCP card host: plain descriptions failed", exc_info=True)
            return tools


__all__ = [
    "CARD_FAMILIES",
    "CHATGPT_MENTION",
    "CHATGPT_POSTS_SHOWN",
    "CHATGPT_PRICE_SHOWN",
    "CardHostMiddleware",
    "NO_CARD",
    "UI_EXTENSION",
    "caller_is_chatgpt",
    "claude_tools",
    "declares_ui",
    "plain_description",
    "remember",
    "renders_cards",
    "stored",
    "tool_client_renders_cards",
    "verdict",
]
