"""In-chat cards (MCP Apps / ChatGPT Apps SDK) — twelve widgets (``WIDGETS``):
``post_cards`` (every draft, schedule, cancel, bulk, preflight, publish and
published-list answer, and ``generate_post``), ``calendar`` (the week),
``media`` (the library, a saved file, a post's image), ``generation`` (an AI
image or video: its price, its making, the result), ``voice`` (a hero's new voice: its words, its samples),
``elements`` (the saved characters and places), ``media_upload``, ``posts``, ``received_replies``, ``my_replies``,
``reply_answers`` and ``performance``.

Three pieces meet here, and each has its own module:

* ``build.py`` — the self-contained HTML of each card and its hashed
  ``ui://postory/<name>.<hash8>.html`` URI, from ``templates/`` (each card's
  HTML with the shared ``_base.css``, ``_bridge.js`` and ``_kit.js``);
* ``payloads.py`` (with ``payload_common``, ``payload_faces``,
  ``payloads_calendar``, ``payloads_replies``, ``payloads_post_cards``,
  ``payloads_media``, ``payloads_generation``, ``payloads_media_upload``,
  ``payloads_elements``, ``payloads_voice``, ``payloads_performance``) —
  the allowlisted data a card draws, built from the tool's own dict (the post
  cards, the calendar and the account faces also from the caller's own rows,
  ``post_card_facts``, ``payload_faces``);
* this module — which tool gets which card (``WIDGETS``), the per-tool
  descriptor ``_meta`` (``tool_registration``, read by ``server.register_tools``),
  the result ``_meta`` (``widget_result``, read by ``StructuredContentStrip``)
  and the ``ui://`` resources themselves (``register_widgets``).

**The data channel is the result's ``_meta["postory.io/widget"]``** (design
note §2b, dispatcher decision 2026-09-24). Neither Claude nor ChatGPT puts a
result's ``_meta`` in the model's context, and both hand it to the card, so the
model keeps reading the same JSON ``content`` as before while the card gets its
own allowlist. ``structuredContent`` stays None — ChatGPT feeds that to the
model, which would bring back the doubling the strip removed. ``channel`` is
the per-widget escape hatch if a host turns out not to forward result
``_meta``: ``"structured"`` puts the same payload in ``structuredContent``.

**Always attached, never negotiated.** The server is stateless, so there is no
session to ask whether the client renders apps; a client that doesn't simply
ignores ``_meta``. The cost is wire bytes, not model context.

Hard rules (§2c; the lint and payload tests enforce them): a card calls only
``WIDGET_READ_TOOLS``, holds no confirmation/bulk token, opens a link only on a
user click through the host, and writes third-party text with ``textContent``.
One exception: the generation card's button, which names the
price, starts that one priced image or video on the user's own click
(``WIDGET_START_TOOLS``, the bridge's ``confirm``: the token of its price and
nothing else), and the voice card's button makes the voice whose words it shows. A second press replays it, so nothing is charged twice.
Its other buttons do one free thing with the file they stand under (``WIDGET_ACT_ARGS``, the bridge's ``act``): save it
as an element, put it on a new draft, price its 1080p.

**The one networked card**: ``media_upload``, hosted
display-only by ``attach_media_from_chat``, uploads the user's files straight to
``/api/mcp/uploads`` — a host bridge cannot carry megabytes of file. Its spec's
``connect`` puts Postory's own origin, and only it, in its CSP
``connectDomains``; every other card keeps ``[]``. It holds no OAuth bearer: its
payload carries an upload token scoped to one draft part for an hour
(``mcp/upload_tokens.py``), and it calls no tool at all.

**Display-only hosts** (widgets v2). A card may also sit on a
MUTATING tool — ``answer_replies``, ``attach_media_from_chat``, the media
writes (``MEDIA_WRITES``), ``save_element``, the makings of an image or video
(``GENERATION_WRITES``) and, every draft, schedule and publish write (``POST_CARD_WRITES``)
— where the user actually waits and approves (``DISPLAY_ONLY_TOOLS``). Such a
tool is named in its spec's
``display_only``, and its descriptor adds ``_meta.ui.visibility: ["model"]``
(MCP Apps: the app may not call it). What keeps the card from acting is the
same as on a read host: the bridge's ``callTool`` refuses anything outside
``WIDGET_READ_TOOLS``, and the payload holds no token, so a card can never
start, pay, approve or send anything (but for ``WIDGET_WRITE_TOOLS``, above). The catalog test holds every host to be
either a read tool or a declared display-only mutating tool.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal, Optional

from fastmcp.resources.template import FunctionResourceTemplate

from app.edition_text import sold
from app.mcp import networks
from app.mcp.widgets.build import built, resource_meta, stale_media
from app.mcp.widgets.payloads import build_payload

#: The result ``_meta`` key a card reads its data from.
PAYLOAD_KEY = "postory.io/widget"

#: The only tools a card's bridge may call (``_bridge.js`` READ_TOOLS mirrors
#: it; ``test_widget_templates_lint.py`` holds the two equal).
WIDGET_READ_TOOLS = (
    "list_posts",
    "search_posts",
    "list_scheduled",
    "list_received_replies",
    "list_replies",
    # The generation card reads its own take until it is made.
    "get_image_generation",
    "get_video_generation",
)


#: The makings the generation and voice cards' button may start, each by its price's
#: one-time token alone (``_bridge.js`` START_TOOLS mirrors it).
WIDGET_START_TOOLS = ("generate_image", "generate_video", "upscale_video", "change_video", "generate_voice")

#: What the generation card's other buttons do themselves with the file it shows, each with these arguments alone
#: (``_bridge.js`` ACT_ARGS mirrors it): free, nothing sent or charged (``upscale_video`` without a token is its price).
WIDGET_ACT_ARGS = {
    "save_element": ("name", "category", "asset_ids"),
    "create_draft": ("asset_ids", "connection_id"),
    "upscale_video": ("video_id",),
}
#: Every writing tool the app side may call.
WIDGET_WRITE_TOOLS = frozenset(WIDGET_START_TOOLS) | frozenset(WIDGET_ACT_ARGS)

#: The tools that answer with the media card, and the mutating
#: ones among them — hosted display-only: the card shows the saved file and
#: never saves anything itself.
MEDIA_TOOLS = ("get_post_media", "list_media_library", "save_media_to_library", "save_video_frame", "edit_audio",
               "put_image_on_background")
MEDIA_WRITES = ("save_media_to_library", "save_video_frame", "edit_audio", "put_image_on_background")
#: The tools that answer with the generation card: an AI image
#: or video priced, being made (a ``pending`` answer is the card's own state),
#: made or failed. ``edit_video`` is free and starts at once; the rest start from the card's button too.
GENERATION_WRITES = ("generate_image", "generate_video", "upscale_video", "change_video", "edit_video")
#: Their reads feed that card as it waits and host none: one file, one card. The model reads a take for its ids
#: too, and each such read drew the same picture again under the first (live on claude.ai).
GENERATION_READS = ("get_image_generation", "get_video_generation")


#: The tools that answer with the post cards, and the mutating
#: ones among them — hosted display-only like ``answer_replies``.
POST_CARD_TOOLS = (
    "create_draft", "duplicate_draft", "update_draft", "attach_media_from_library", "get_draft", "list_drafts",
    "generate_post", "get_generation",
    "schedule_draft", "cancel_scheduled", "bulk_deliveries", "bulk_drafts",
    "preflight_publish", "publish_draft", "get_publish_status", "list_published",
)
POST_CARD_WRITES = (
    "create_draft", "duplicate_draft", "update_draft", "attach_media_from_library", "generate_post", "schedule_draft",
    "cancel_scheduled", "bulk_deliveries", "bulk_drafts", "preflight_publish",
    "publish_draft",
)
#: The post cards' tools whose ``pending`` answer still gets a card: a
#: delivery queued for later is ``pending`` — ``schedule_draft``'s own answer
#: for one account (the row's status, ``schedule_ops.schedule_body``) and
#: ``get_publish_status``'s. The gate exists for the auto-refresh ``pending``
#: of a read (``auto_refresh.pending_result``), which carries no card data.
#: ``publish_draft``'s ``pending`` (not landed yet) stays card-less: the
#: model polls ``get_publish_status``, which draws it. The several-account
#: schedule and ``bulk_deliveries`` answer with no top-level ``status``.
POST_CARD_PENDING = ("get_publish_status", "schedule_draft")


#: The networks the card descriptions name, from the network registry:
#: every publish network, and the ones Postory reads back.
_PUBLISH = networks.names(networks.publish_platforms(), "and")
_ARCHIVE = networks.names(networks.archive_platforms())


@dataclass(frozen=True)
class WidgetSpec:
    name: str
    template: str
    tools: tuple[str, ...]
    title: str
    description: str
    channel: Literal["meta", "structured"] = "meta"
    #: The mutating tools among ``tools`` — hosted display-only (module docstring).
    display_only: tuple[str, ...] = ()
    #: Read tools that fill a card already open and host none of their own.
    feeds: tuple[str, ...] = ()
    #: The card calls Postory over the network (``connectDomains``): the upload
    #: card alone (module docstring).
    connect: bool = False

    @property
    def uri(self) -> str:
        return built(self.name, self.template, self.description, self.connect)[0]

    @property
    def html(self) -> str:
        return built(self.name, self.template, self.description, self.connect)[1]


WIDGETS: dict[str, WidgetSpec] = {
    spec.name: spec
    for spec in (
        WidgetSpec(
            name="posts",
            template="posts.html",
            tools=("list_posts", "search_posts"),
            title="Posts",
            description=(
                f"A card listing the user's {_ARCHIVE} posts with "
                "their metrics, sortable, with links to each post."
            ),
        ),
        WidgetSpec(
            name="performance",
            template="performance.html",
            tools=("get_performance_summary", "get_post_stats"),
            title="Performance",
            description=(
                f"A read-only card showing how the user's {_ARCHIVE} "
                "posts did over a period — views, likes, replies, reposts, the "
                "engagement rate and its change, a daily series, the best day "
                "and hour, results by media type and the top posts — or one "
                "post's counts and its daily readings."
            ),
        ),
        WidgetSpec(
            name="media",
            template="media.html",
            tools=MEDIA_TOOLS,
            title="Media",
            description=(
                # No "AI image" here — one text for every client,
                # Claude's connector included (``claude_catalog``).
                "A read-only card showing the user's Postory media library as "
                "a grid of files and folders, one image, or a saved post's "
                "image with its source link."
            ),
            display_only=MEDIA_WRITES,
        ),
        WidgetSpec(
            name="elements",
            template="elements.html",
            tools=("list_elements", "save_element"),
            title="Characters and places",
            description=(
                "A read-only card showing the characters, places, props and "
                "other elements the user saved in Postory, as pictures with "
                "their names, or one of them with its text and links."
            ),
            display_only=("save_element",),
        ),
        WidgetSpec(
            name="generation",
            template="generation.html",
            tools=GENERATION_WRITES,
            feeds=GENERATION_READS,
            title="AI image or video",
            description=(
                "A card showing one AI image or video: "
                + sold("its price and settings", "its settings and any price")
                + " before the user's yes, its progress while it is made, then the "
                "finished picture or a player, with where it was saved."
            ),
            display_only=GENERATION_WRITES,
        ),
        WidgetSpec(
            name="voice",
            template="voice.html",
            tools=("generate_voice",),
            title="New voice",
            description=(
                "A card showing a new voice for a video's character: the words "
                "its sample says before the user's yes, then the samples to "
                "play, or where to connect ElevenLabs or MiniMax."
            ),
            display_only=("generate_voice",),
        ),
        WidgetSpec(
            name="calendar",
            template="calendar.html",
            tools=("list_scheduled",),
            title="Scheduled posts",
            description=(
                "A read-only week view of the user's scheduled, failed and "
                f"published Postory deliveries on {_PUBLISH}, with "
                "links to each published post."
            ),
        ),
        WidgetSpec(
            name="received_replies",
            template="received_replies.html",
            tools=("list_received_replies", "get_replies_to_answer"),
            title="Replies to you",
            description=(
                f"A card listing replies other people left on the user's "
                f"{_ARCHIVE} posts, with parent context and native links."
            ),
        ),
        WidgetSpec(
            name="my_replies",
            template="my_replies.html",
            tools=("list_replies", "search_replies", "search_replies_by_parent"),
            title="Your replies",
            description=(
                f"A card listing the user's own {_ARCHIVE} replies "
                "with the post each answers and their metrics."
            ),
        ),
        WidgetSpec(
            name="reply_answers",
            template="reply_answers.html",
            tools=("answer_replies",),
            title="Replies to send",
            description=(
                "A read-only card showing the replies about to be sent or just "
                "sent, when each goes, and what still needs approval."
            ),
            display_only=("answer_replies",),
        ),
        WidgetSpec(
            name="media_upload",
            template="media_upload.html",
            tools=("attach_media_from_chat",),
            title="Add images to your draft",
            description=(
                "A card where the user drops or picks images or a video for a "
                "saved Postory draft, with upload progress, the files that "
                "landed and a Remove button for each."
            ),
            display_only=("attach_media_from_chat",),
            connect=True,
        ),
        WidgetSpec(
            name="post_cards",
            template="post_cards.html",
            tools=POST_CARD_TOOLS,
            title="Your posts",
            description=(
                "A read-only card showing the posts an action saved, scheduled, "
                "moved, cancelled or published: each post's account, networks, "
                "picture, text, time and state, with links to Postory and to "
                "each published post."
            ),
            display_only=POST_CARD_WRITES,
        ),
    )
}

#: tool name → its card.
TOOL_WIDGET: dict[str, WidgetSpec] = {
    tool: spec for spec in WIDGETS.values() for tool in spec.tools
}

#: tool name → the open card its answer fills.
TOOL_FEEDS: dict[str, WidgetSpec] = {
    tool: spec for spec in WIDGETS.values() for tool in spec.feeds
}

#: A card URI, as ``build.built`` makes it: ``ui://postory/<name>.<hash8>.html``.
CARD_URI = re.compile(r"ui://postory/([a-z_]+)\.([0-9a-f]{8})\.html")


def stale_widget(uri: Any) -> Optional[str]:
    """The card a card-shaped URI names when it is not a current one, or None.

    Hosts cache a card by URI and read it again after a catalog change has
    re-hashed every card (a real ChatGPT user), so such a URI is a
    host's old pointer: ``register_widgets`` serves it the current card.
    """
    match = CARD_URI.fullmatch(str(uri)) if uri is not None else None
    if match is None or match.group(1) not in WIDGETS or match.group(0) in widget_uris():
        return None
    return match.group(1)


def tool_ui_uri(tool_name: str) -> Optional[str]:
    """The ``ui://`` URI of ``tool_name``'s card, or None."""
    spec = TOOL_WIDGET.get(tool_name)
    return spec.uri if spec else None


#: The mutating tools that host a card, display-only (module docstring).
DISPLAY_ONLY_TOOLS: frozenset[str] = frozenset(
    tool for spec in WIDGETS.values() for tool in spec.display_only
)


def tool_registration(tool_name: str) -> Optional[tuple[dict, dict]]:
    """``(app, meta)`` for ``server.tool`` — None for a tool with no card.

    ``app`` becomes the descriptor's ``_meta.ui`` (MCP Apps); ``meta`` carries
    ChatGPT's aliases. ``openai/widgetAccessible`` is what lets the ChatGPT
    card call a read tool back (sort chips, "Load more") — MCP Apps hosts
    allow it by default. It stays on a display-only
    host too: whether ChatGPT reads it on the hosting tool or on the called
    one is unsettled, and a start card that cannot reach its get tool never
    updates. A display-only host adds ``visibility: ["model"]`` — the app may
    not call it; one a card's button calls (``WIDGET_WRITE_TOOLS``) names both. Kept to the minimum: this ``_meta`` is capped per tool
    (``test_tool_manifest.py``). A tool that only feeds a card (``TOOL_FEEDS``)
    names no card, and stays callable by one.
    """
    if tool_name in TOOL_FEEDS:
        return {"visibility": ["model", "app"]}, {"openai/widgetAccessible": True}
    uri = tool_ui_uri(tool_name)
    if uri is None:
        return None
    app: dict = {"resourceUri": uri}
    if tool_name in DISPLAY_ONLY_TOOLS:
        app["visibility"] = ["model", "app"] if tool_name in WIDGET_WRITE_TOOLS else ["model"]
    return (
        app,
        {"openai/outputTemplate": uri, "openai/widgetAccessible": True},
    )


def reads_caller_rows(tool_name: str) -> bool:
    """Whether ``tool_name``'s card reads the caller's own rows (the post
    cards): the middleware then builds it off the event loop, for that caller."""
    from app.mcp.widgets.payloads import CALLER_BUILDERS

    return tool_name in CALLER_BUILDERS and (tool_name in TOOL_WIDGET or tool_name in TOOL_FEEDS)


def widget_result(
    tool_name: str, body: Any, arguments: Optional[dict], *, user_id=None, image_generation: bool = True
) -> Optional[tuple[dict, Optional[dict]]]:
    """``(meta_additions, structured_content)`` for a successful widget-tool
    result, or None when the tool has no card or the payload cannot be built.

    ``structured_content`` is None on the default ``meta`` channel.
    ``user_id`` is the caller, for a card that reads their rows
    (``reads_caller_rows``); such a card is never built without one.
    ``image_generation=False`` (Claude's connector, ``claude_catalog``): the
    card offers no AI image (the payload's ``generate`` is dropped).
    """
    spec = TOOL_WIDGET.get(tool_name) or TOOL_FEEDS.get(tool_name)
    if spec is None or not isinstance(body, dict):
        return None
    if body.get("status") == "pending" and tool_name not in (*GENERATION_WRITES, *GENERATION_READS, *POST_CARD_PENDING):
        return None
    payload = build_payload(tool_name, body, arguments, user_id)
    if payload is None:
        return None
    if not image_generation:
        payload.pop("generate", None)
    if spec.channel == "structured":
        return {}, payload
    return {PAYLOAD_KEY: payload}, None


def widget_uris() -> frozenset[str]:
    """Every current card URI — telemetry's allowlist for ``uri``."""
    return frozenset(spec.uri for spec in WIDGETS.values())


def register_widgets(server: Any) -> None:
    """Register each card as a ``ui://`` resource on ``server``, and beside it
    a template ``ui://postory/<name>.{digest}.html`` that serves the same card
    to a host's cached URI from an earlier catalog (``stale_widget``).

    The ``ui://`` scheme makes fastmcp serve it as
    ``text/html;profile=mcp-app``; ``app`` becomes ``_meta.ui`` (CSP, border,
    domain) on the listing AND on each ``resources/read`` content item, which
    is where MCP Apps hosts read the CSP from. ``meta`` adds ChatGPT's
    ``openai/widget*`` aliases. The template carries the same ``_meta`` on its
    read (fastmcp ``ResourceTemplate.convert_result``), is listed only in
    ``resources/templates/list``, and yields to the exact resource, which
    fastmcp reads first.
    """
    from app.mcp.registry import TOOL_MANIFEST

    for spec in WIDGETS.values():
        if not any(tool in TOOL_MANIFEST for tool in spec.tools):
            # Its tool is not served (behind its flag): no card.
            continue
        ui, legacy = resource_meta(spec.description, spec.connect)
        server.resource(
            spec.uri,
            name=f"widget_{spec.name}",
            title=spec.title,
            description=spec.description,
            meta=legacy,
            app=ui,
        )(_reader(spec.html))
        server.add_template(_StaleCardTemplate.from_function(
            _stale_reader(stale_media(spec.html) if spec.name == "media" else spec.html),
            uri_template=f"ui://postory/{spec.name}.{{digest}}.html",
            name=f"widget_{spec.name}_stale",
            title=spec.title,
            description=spec.description,
            meta={**legacy, "ui": ui},
        ))


class _StaleCardTemplate(FunctionResourceTemplate):
    """Matches only an 8-hex digest, so any other URI stays not found (no
    template match), exactly as before the template existed."""

    def matches(self, uri: str) -> Optional[dict[str, Any]]:
        params = super().matches(uri)
        return params if params and CARD_URI.fullmatch(uri) else None


def _reader(html: str):
    """A no-argument read function (a parameter would make it a template)."""

    def read_widget() -> str:
        return html

    return read_widget


def _stale_reader(html: str):
    """The template's read function: its ``digest`` is matched, never used."""

    def read_stale_widget(digest: str) -> str:
        return html

    return read_stale_widget


__all__ = [
    "CARD_URI",
    "DISPLAY_ONLY_TOOLS",
    "PAYLOAD_KEY",
    "POST_CARD_TOOLS",
    "POST_CARD_WRITES",
    "TOOL_FEEDS",
    "TOOL_WIDGET",
    "WIDGETS",
    "WIDGET_READ_TOOLS",
    "WIDGET_START_TOOLS",
    "WidgetSpec",
    "reads_caller_rows",
    "register_widgets",
    "stale_widget",
    "tool_registration",
    "tool_ui_uri",
    "widget_result",
    "widget_uris",
]
