"""How a host FINDS a card: the tool descriptor, the ``ui://`` resource, its CSP.

Claude and ChatGPT read a tool's ``_meta.ui.resourceUri`` (ChatGPT also
``openai/outputTemplate``) at ``tools/list``, preload that resource and cache it
by URI. So each rule here breaks a card without breaking any tool:

* a card is only ever on a READ tool of the manifest, and only the tools that
  own one carry ``_meta.ui`` — every other descriptor is unchanged;
* the URI a tool names is one the server lists, and it is content-hashed: a
  CSP change (a new R2 host) is a new URI, or hosts keep the stale document;
* the resource is served as ``text/html;profile=mcp-app`` with its CSP on the
  ``resources/read`` content item (where MCP Apps hosts read it): no
  ``connectDomains`` — a card reaches Postory through the host, never the
  network — and image origins only; the ONE exception is the upload card,
  whose ``connectDomains`` is Postory's own origin alone;
* ``settings.mcp_widget_domain`` feeds ChatGPT's ``openai/widgetDomain`` only;
  ``_meta.ui.domain`` is the MCP Apps host's to assign and never set by us;
* a host's cached URI of a known card from an earlier catalog still reads the
  current card;
* a card fetch is counted as ``$mcp_widget_read`` with OUR URI, ``stale:<name>``
  or none.
"""

from __future__ import annotations

import re

import pytest
from fastmcp import Client, FastMCP

from app.config import settings
from app.mcp import observe, telemetry
from app.mcp.registry import MUTATING_CLASSES, TOOL_MANIFEST
from app.mcp.server import mcp as production_mcp
from app.mcp.widgets import (
    DISPLAY_ONLY_TOOLS,
    TOOL_FEEDS,
    TOOL_WIDGET,
    WIDGET_READ_TOOLS,
    WIDGET_WRITE_TOOLS,
    WIDGETS,
    register_widgets,
    tool_registration,
    widget_uris,
)
from app.mcp.widgets import build

URI = re.compile(r"^ui://postory/([a-z_]+)\.[0-9a-f]{8}\.html$")
#: Each network's media CDN, from its registry entry (``media_origins``), in the
#: registry's order. A host the user chooses (a Mastodon account on any server) is
#: never listed: its avatar drops to initials (``_media_source_link``); Telegram's
#: chat photos are copied to Postory's own media, so it needs none.
IMAGE_ORIGINS = [
    "https://pbs.twimg.com", "https://*.cdninstagram.com", "https://cdn.bsky.app",
    "https://video.cdn.bsky.app", "https://media.licdn.com", "https://*.fbcdn.net",
    "https://*.tiktokcdn.com", "https://*.tiktokcdn-us.com", "https://*.tiktokcdn-eu.com",
    "https://i.pinimg.com", "https://files.mastodon.social", "https://cdn.discordapp.com",
]


def _probe(middleware: list | None = None) -> FastMCP:
    server = FastMCP("widgets-probe", middleware=middleware or [])
    register_widgets(server)
    return server


def test_every_card_sits_on_a_read_tool_or_a_declared_display_only_host():
    """A card is on a read tool, or on a mutating tool its spec names
    ``display_only`` (widgets v2). Every tool a card may CALL is a read that
    hosts a card — a card never reaches a mutating tool."""
    for name, spec in WIDGETS.items():
        match = URI.match(spec.uri)
        assert match and match.group(1) == name, spec.uri
        assert spec.channel == "meta", (
            f"{name}: the structured channel puts the payload in the model's "
            "context (ChatGPT feeds structuredContent to it); it is an escape "
            "hatch, not a default"
        )
        assert set(spec.display_only) <= set(spec.tools), name
        for tool in spec.tools:
            assert tool in TOOL_MANIFEST, tool
            if tool in spec.display_only:
                assert not TOOL_MANIFEST[tool].read_only, f"{tool}: a read needs no display_only"
            else:
                assert TOOL_MANIFEST[tool].tool_class not in MUTATING_CLASSES, f"{tool} has a card but is not a read"
    assert DISPLAY_ONLY_TOOLS == {
        "answer_replies", "attach_media_from_chat",
        "generate_post",  # The drafts it saved, shown read-only
        # Every draft, schedule and publish write shows the post cards.
        "create_draft", "update_draft", "schedule_draft", "cancel_scheduled",
        "bulk_deliveries", "bulk_drafts", "preflight_publish", "publish_draft",
        "duplicate_draft",  # The copy answers as other draft writes, its card included
        "attach_media_from_library",  # 12-12: the post with the picture or video just put on it
        # The media card shows a saved file.
        "save_media_to_library", "save_video_frame", "edit_audio", "put_image_on_background",
        "save_element",  # 12-12: the saved character or place, its pictures
        # 12-12: the generation card shows an AI image's or video's price, making and result.
        "generate_image", "generate_video", "edit_video", "upscale_video", "change_video",
        "generate_voice",  # 12-12: a hero's new voice, its words, then its samples
    }
    for tool in WIDGET_READ_TOOLS:
        assert TOOL_MANIFEST[tool].tool_class not in MUTATING_CLASSES, tool
        assert tool in TOOL_WIDGET or tool in TOOL_FEEDS, f"{tool} is callable from a card but feeds none"
    assert set(WIDGET_READ_TOOLS).isdisjoint(DISPLAY_ONLY_TOOLS)


def test_card_callbacks_force_saved_data_even_when_model_requested_refresh():
    """Catalog hints cover all model modes; card callbacks never spend credits."""
    from app.mcp.widgets.payload_common import ARG_KEYS, _args

    for tool in WIDGET_READ_TOOLS:
        if "refresh" in ARG_KEYS[tool]:
            for original in ({}, {"refresh": True}, {"refresh": False}):
                assert _args(tool, original)["refresh"] is False


def test_a_display_only_host_is_hidden_from_the_app():
    for tool in TOOL_WIDGET:
        app, meta = tool_registration(tool)
        assert app["resourceUri"] == meta["openai/outputTemplate"] == TOOL_WIDGET[tool].uri
        if tool in WIDGET_WRITE_TOOLS:  # a card's own button calls it
            assert app["visibility"] == ["model", "app"], tool
        elif tool in DISPLAY_ONLY_TOOLS:
            assert app["visibility"] == ["model"], tool
        else:
            assert "visibility" not in app, tool


async def test_the_served_descriptors_point_at_listed_resources():
    listed = {str(r.uri) for r in await production_mcp.list_resources()}
    assert widget_uris() <= listed
    for tool in await production_mcp.list_tools():
        meta = tool.to_mcp_tool().model_dump(mode="json", by_alias=True).get("_meta") or {}
        if tool.name in TOOL_WIDGET:
            uri = meta["ui"]["resourceUri"]
            assert uri == meta["openai/outputTemplate"] == TOOL_WIDGET[tool.name].uri
            assert meta["openai/widgetAccessible"] is True
            assert uri in listed
            if tool.name in DISPLAY_ONLY_TOOLS:
                assert meta["ui"]["visibility"][0] == "model", tool.name
        elif tool.name in TOOL_FEEDS:
            # Callable by the open card it fills, drawing none of its own.
            assert meta["ui"] == {"visibility": ["model", "app"]} and meta["openai/widgetAccessible"] is True
            assert "openai/outputTemplate" not in meta
        else:
            assert "ui" not in meta and "openai/outputTemplate" not in meta, tool.name
    assert tool_registration("list_accounts") is None


async def test_the_uris_hosts_were_seen_caching_still_serve_their_card():
    """URIs hosts read after a re-hash (Product analytics ``$mcp_widget_read``, prod
    2026-10-20..24), once listed by hand, now served by the stale template."""
    seen = {
        "posts": "d611d296", "media": "c2a648a0", "calendar": "942c137d",
        "received_replies": "f14a4f15", "my_replies": "3e95fadd",
        "reply_answers": "b3e23e13",
    }
    async with Client(_probe()) as client:
        for name, digest in seen.items():
            uri = f"ui://postory/{name}.{digest}.html"
            assert uri != WIDGETS[name].uri
            read = await client.read_resource_mcp(uri)
            text = read.contents[0].text
            assert text == (build.stale_media(WIDGETS[name].html) if name == "media" else WIDGETS[name].html), name
            if name == "media":  # a tool list from before 4.8.0 opens generate_image in it
                assert text.count("<!doctype html>") == 1 and text.count("</html>") == 1
                assert text.index("B.start = function") < text.index('name: "media",\n    fromRaw: fromRaw')
                assert 'name: "generation",\n    fromRaw: fromRaw' in text and ".gn-stage {" in text
                assert "delete p.start;" in text  # that list lets no card start a making


async def test_resources_read_serves_the_card_under_its_csp(monkeypatch):
    monkeypatch.setattr(settings, "r2_public_url", None)
    monkeypatch.setattr(settings, "mcp_card_media_origins", "")
    monkeypatch.setattr(settings, "mcp_widget_domain", None)
    build.built.cache_clear()
    try:
        async with Client(_probe()) as client:
            listing = {str(r.uri): r for r in await client.list_resources()}
            assert set(listing) == widget_uris()
            for spec in WIDGETS.values():
                read = await client.read_resource_mcp(spec.uri)
                item = read.contents[0]
                wire = item.model_dump(mode="json", by_alias=True)
                assert wire["mimeType"] == "text/html;profile=mcp-app"
                assert item.text == spec.html and "<!-- @inline" not in item.text
                meta = wire["_meta"]
                csp = meta["ui"]["csp"]
                connects = [settings.mcp_public_origin.rstrip("/")] if spec.connect else []
                assert spec.connect == (spec.name == "media_upload"), spec.name
                assert csp["connectDomains"] == connects
                assert csp["resourceDomains"] == IMAGE_ORIGINS
                assert meta["openai/widgetCSP"]["connect_domains"] == connects
                assert meta["openai/widgetCSP"]["resource_domains"] == IMAGE_ORIGINS
                assert meta["openai/widgetDescription"] == spec.description
                assert "domain" not in meta["ui"] and "openai/widgetDomain" not in meta
    finally:
        build.built.cache_clear()


def test_only_the_upload_card_connects_and_only_to_postory(monkeypatch):
    monkeypatch.setattr(settings, "mcp_public_base_url", "https://api.postory.test")
    assert build.connect_domains(False) == []
    assert build.connect_domains(True) == [settings.mcp_public_origin.rstrip("/")]
    assert [n for n, s in WIDGETS.items() if s.connect] == ["media_upload"]
    ui, legacy = build.resource_meta("d", connect=True)
    assert ui["csp"]["connectDomains"] == legacy["openai/widgetCSP"]["connect_domains"]
    assert ui["csp"]["connectDomains"] == [settings.mcp_public_origin.rstrip("/")]


def test_a_new_image_origin_is_a_new_uri(monkeypatch):
    """Hosts cache a card by URI: the CSP is part of the hash."""
    monkeypatch.setattr(settings, "r2_public_url", None)
    monkeypatch.setattr(settings, "mcp_card_media_origins", "")
    build.built.cache_clear()
    try:
        before = WIDGETS["posts"].uri
        monkeypatch.setattr(settings, "r2_public_url", "https://media.postory.test/bucket")
        build.built.cache_clear()
        after = WIDGETS["posts"].uri
        assert before != after and URI.match(after)
        assert build.resource_domains() == [*IMAGE_ORIGINS, "https://media.postory.test"]
        # Not https → never an allowed origin.
        monkeypatch.setattr(settings, "r2_public_url", "http://media.postory.test")
        assert build.resource_domains() == IMAGE_ORIGINS
    finally:
        build.built.cache_clear()


def test_extra_media_origins_are_bare_https_origins_only(monkeypatch):
    """MCP_CARD_MEDIA_ORIGINS (a tunnel in front of a dev MinIO, a media custom
    domain) adds Postory's own media hosts beside R2's — each a bare https
    origin; http, a path, userinfo or a wildcard never opens the CSP."""
    monkeypatch.setattr(settings, "r2_public_url", "https://media.postory.test/bucket")
    monkeypatch.setattr(settings, "mcp_card_media_origins",
                        " https://tunnel.postory.test , https://media.postory.test/,http://plain.test,"
                        "https://path.test/bucket,https://*.wild.test,https://u@user.test,*,https://port.test:8443")
    build.built.cache_clear()
    try:
        assert build.media_origins() == [
            "https://media.postory.test", "https://tunnel.postory.test", "https://port.test:8443"]
        assert build.resource_domains() == [*IMAGE_ORIGINS, *build.media_origins()]
        # csp_allows reads the same list: what the card's CSP loads, and only that.
        assert build.csp_allows("https://tunnel.postory.test/postory-media/a.jpg")
        assert build.csp_allows("https://port.test:8443/a.jpg")
        assert not build.csp_allows("https://port.test/a.jpg")
        for refused in ("http://plain.test/a.jpg", "https://a.wild.test/a.jpg", "https://user.test/a.jpg",
                        "https://path.test/bucket/a.jpg", "https://evil.test/a.jpg"):
            assert not build.csp_allows(refused), refused
        ui, legacy = build.resource_meta("d")
        assert ui["csp"]["resourceDomains"] == legacy["openai/widgetCSP"]["resource_domains"] == build.resource_domains()
        # Unset, the list is R2's alone; an http R2 (a dev MinIO) adds nothing.
        monkeypatch.setattr(settings, "mcp_card_media_origins", "")
        monkeypatch.setattr(settings, "r2_public_url", "http://minio.dev.localhost:9100/postory-media")
        assert build.media_origins() == [] and build.resource_domains() == IMAGE_ORIGINS
        monkeypatch.setattr(settings, "r2_public_url", "https://u:p@media.postory.test")
        assert build.media_origins() == []
    finally:
        build.built.cache_clear()


async def test_a_card_fetch_is_counted_by_its_uri(monkeypatch):
    seen: list[dict] = []
    monkeypatch.setattr(telemetry, "widget_read", lambda **kw: seen.append(kw))
    uri = WIDGETS["calendar"].uri
    async with Client(_probe([observe.McpTelemetryMiddleware()])) as client:
        await client.read_resource_mcp(uri)
    assert [(str(e["uri"]), e["is_error"]) for e in seen] == [(uri, False)]


async def test_a_never_registered_hash_of_a_known_card_serves_the_current_card(monkeypatch):
    """Hosts cache a card by URI and read it after a catalog re-hash (a real
    ChatGPT user): any ``<name>.<hash8>`` of a known card serves
    the current card under the same ``_meta``; anything else still fails."""
    seen: list[dict] = []
    monkeypatch.setattr(telemetry, "widget_read", lambda **kw: seen.append(kw))
    stale = "ui://postory/posts.deadbeef.html"
    assert stale != WIDGETS["posts"].uri
    async with Client(_probe([observe.McpTelemetryMiddleware()])) as client:
        old = (await client.read_resource_mcp(stale)).contents[0]
        new = (await client.read_resource_mcp(WIDGETS["posts"].uri)).contents[0]
        old_wire = old.model_dump(mode="json", by_alias=True)
        new_wire = new.model_dump(mode="json", by_alias=True)
        assert old_wire.pop("uri") == stale
        assert new_wire.pop("uri") == WIDGETS["posts"].uri
        assert old_wire == new_wire and old.text == WIDGETS["posts"].html
        for bad in (
            "ui://postory/unknown.deadbeef.html",
            "ui://postory/posts.DEADBEEF.html",
            "ui://postory/posts.deadbee.html",
            "ui://postory/posts.dead.beef.html",
            "ui://postory/posts.deadbeef.js",
        ):
            with pytest.raises(Exception, match="Resource not found"):
                await client.read_resource_mcp(bad)
        listed = {str(r.uri) for r in await client.list_resources()}
        assert listed == widget_uris() == {spec.uri for spec in WIDGETS.values()}


