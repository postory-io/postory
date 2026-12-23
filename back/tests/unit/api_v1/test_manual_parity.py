"""The fourth side of the parity table: what the app does by hand. Whatever a
user does by hand, the chat, MCP and /api/v1 do too, shipped together.

Every write route (POST, PUT, PATCH, DELETE) the web app serves outside the
public API — read from the FastAPI app's own route table — sits in exactly one
of:

* :data:`MANUAL` — the operation(s) of ``test_mcp_rest_parity`` that do the
  same thing (a PARITY row, an MCP_ONLY tool or a REST_ONLY route);
* :data:`NOT_AN_OPERATION` — a route family that is no user capability or must
  stay web-only, with its reason (a key with a method names one route; a bare
  path, every write at or under it);
* :data:`MANUAL_GAP` — a capability the user has by hand and no MCP tool or
  /api/v1 route has yet: INTEGRATIONS' backlog for those two halves. The chat
  half is AGENT's and enters ``CHAT_GAP`` once the operation exists.

It fails when a write route is in none or in more than one, or when an entry
names a route (or a family matching no route) that is no longer served. A new
by-hand write route fails the unit suite until it gets its operation or a
named reason.

What it cannot see: reads (GET) are out of scope — a by-hand view no tool
reads is not caught. A mapped route's fields are not compared with its
operation's: a field the composer sends that the tool lacks shows only where
it has its own route (as the Auto-plug's plug_* fields did).
"""

from __future__ import annotations

from typing import NamedTuple

import pytest
from fastapi.routing import APIRoute

from app import edition
from app.api.routes.v1 import public_routes
from tests.unit.api_v1.test_mcp_rest_parity import MCP_ONLY, PARITY, REST_ONLY, V1

pytestmark = pytest.mark.unit

WRITES = frozenset({"POST", "PUT", "PATCH", "DELETE"})

#: Mounted only under ENVIRONMENT=e2e (app/main.py), never in production or this suite.
E2E = "/api/_e2e"


def _manual(**routes: set[str]) -> dict[str, frozenset[str]]:
    return {route: frozenset(ops) for route, ops in routes.items()}


#: by-hand write route -> the operations doing the same (PARITY op names,
#: MCP_ONLY tools, REST_ONLY routes).
MANUAL: dict[str, frozenset[str]] = {
    # The composer.
    # Its plug_* fields: create_draft, then set_auto_plug.
    "POST /api/posts": frozenset({"create_draft", "set_auto_plug"}),
    # Its plug_* fields are set_auto_plug's.
    "PUT /api/posts/{post_id}": frozenset({"update_draft", "set_auto_plug"}),
    "POST /api/posts/{post_id}/duplicate": frozenset({"duplicate_draft"}),
    # status archived / draft.
    "PATCH /api/posts/{post_id}/status": frozenset({"archive_draft", "restore_draft"}),
    "POST /api/posts/{post_id}/unschedule": frozenset({"cancel_scheduled"}),
    "DELETE /api/posts/{post_id}": frozenset({f"DELETE {V1}/drafts/{{post_id}}"}),
    # Clear archived: POST /api/v1/drafts/bulk action delete (API only).
    "DELETE /api/posts": frozenset({"bulk_drafts"}),
    # The user's labels (the app's tags), one writer each.
    "POST /api/post-labels": frozenset({"save_label"}),
    "PATCH /api/post-labels/{label_id}": frozenset({"save_label"}),
    "DELETE /api/post-labels/{label_id}": frozenset({"delete_label"}),
    # The user's Sets: saved starting points; a draft from one is create_draft's `set`.
    "POST /api/sets": frozenset({"save_set"}),
    "PATCH /api/sets/{set_id}": frozenset({"save_set"}),
    "DELETE /api/sets/{set_id}": frozenset({"delete_set"}),
    "POST /api/sets/{set_id}/draft": frozenset({"create_draft"}),
    # A post's labels, by name on update_draft.
    "PUT /api/posts/{post_id}/labels": frozenset({"update_draft"}),
    "PUT /api/posts/{post_id}/labels/{label_id}": frozenset({"update_draft"}),
    "DELETE /api/posts/{post_id}/labels/{label_id}": frozenset({"update_draft"}),
    # Share preview and Request approval; share_preview on create_draft and
    # schedule_draft makes the preview link too.
    "POST /api/posts/{post_id}/share-link": frozenset({"create_preview_link", "create_draft", "schedule_draft"}),
    "DELETE /api/posts/{post_id}/share-link": frozenset({"revoke_preview_link"}),
    "POST /api/posts/{post_id}/review-request": frozenset({"request_review"}),
    "DELETE /api/posts/{post_id}/review-request": frozenset({"revoke_review_link"}),
    # Attachments.
    **_manual(**{
        "POST /api/posts/{post_id}/media/upload": {f"POST {V1}/media", "attach_media_from_chat"},
        "POST /api/posts/{post_id}/media/{media_id}/confirm": {f"POST {V1}/media/{{media_id}}/attach"},
        "DELETE /api/posts/{post_id}/media/{media_id}": {"remove_media"},
        "PATCH /api/posts/{post_id}/media/{media_id}": {"update_media_alt"},
        # update_draft's media_ids re-order a part's media.
        "PUT /api/posts/{post_id}/media/reorder": {"update_draft"},
        "POST /api/posts/{post_id}/media/from-library": {"attach_media_from_library"},
        "POST /api/media-library": {"save_media_to_library"},
        # Save frame's server fallback: Save to library, and Download (an AI app or a script saves it and gets its url).
        "POST /api/media-library/{asset_id}/frame": {"save_video_frame"},
        "POST /api/media-library/{asset_id}/frame/image": {"save_video_frame"},
        # Put on a background: the window, and a composer save that puts the framed picture on the post (`replace`).
        "POST /api/media-library/backdrop": {"put_image_on_background"},
        # The same on a chat's post card, at once (`replace`).
        "PUT /api/posts/{post_id}/media/{media_id}/picture": {"put_image_on_background"},
        # The Media page: a file straight into the library, folders, moves, order, a file's
        # alt and keep, Media settings, and the permanent deletes (API only).
        "POST /api/media-library/upload": {"upload_media"},
        "POST /api/media-library/{asset_id}/confirm": {"confirm_media_upload"},
        "POST /api/media-library/folders": {"save_media_folder"},
        "PATCH /api/media-library/folders/{folder_id}": {"save_media_folder"},
        "DELETE /api/media-library/folders/{folder_id}": {"delete_media_folder"},
        "POST /api/media-library/move": {"update_library_media"},
        "POST /api/media-library/reorder": {"update_library_media"},
        "PATCH /api/media-library/{asset_id}": {"update_library_media"},
        "PATCH /api/media-library/settings": {"update_media_settings"},
        "PUT /api/media-library/retention": {"update_media_settings"},
        "DELETE /api/media-library/{asset_id}": {f"DELETE {V1}/media-library/{{asset_id}}"},
        "POST /api/media-library/delete": {f"POST {V1}/media-library/delete"},
        "POST /api/media-library/delete/preview": {f"POST {V1}/media-library/delete/preview"},
        "POST /api/images/generate": {"generate_image"},
        "POST /api/videos/generate": {"generate_video"},
        "POST /api/videos/quote": {"generate_video"},  # its quote step
        # Recreate in 1080p: the dialog's prices are the tool's quote, its start the tool's start.
        "POST /api/videos/upscale/options": {"upscale_video"},
        "POST /api/videos/upscale": {"upscale_video"},
        "POST /api/videos/change/options": {"change_video"},
    }),
    # Publishing and the calendar (its routes keep the old /api/v1 prefix, no operation).
    **_manual(**{
        "POST /api/publish-tasks/": {"publish_draft"},
        "POST /api/publish-tasks/batch": {"publish_draft"},
        "POST /api/accounts/x/publish": {"publish_draft"},
        "POST /api/accounts/threads/publish": {"publish_draft"},
        "POST /api/accounts/bluesky/publish": {"publish_draft"},
        "POST /api/accounts/linkedin/publish": {"publish_draft"},
        f"POST {V1}/scheduled-posts/": {"schedule_draft", "bulk_deliveries"},
        f"PUT {V1}/scheduled-posts/plans/{{post_id}}": {"schedule_draft", "bulk_deliveries"},
        # Reschedule or cancel.
        f"PATCH {V1}/scheduled-posts/{{scheduled_post_id}}": {"bulk_deliveries", "cancel_scheduled"},
        # Failed deliveries sent again at a time (the chat's schedule.retry is schedule_draft).
        f"POST {V1}/scheduled-posts/re-arm": {"schedule_draft", "bulk_deliveries"},
        # A queued delivery sent now: cancel_scheduled (back to draft), then publish_draft.
        f"POST {V1}/scheduled-posts/{{scheduled_post_id}}/publish-now": {"cancel_scheduled", "publish_draft"},
        # A sent post's menu and the calendar's remove: the edit on MCP and the API, the
        # permanent deletes on the API only.
        "POST /api/posts/{post_id}/edit-on-platform": {"edit_published_post"},
        "POST /api/posts/{post_id}/delete-from-platform": {f"POST {V1}/posts/{{post_id}}/delete-from-network"},
        f"DELETE {V1}/scheduled-posts/{{scheduled_post_id}}": {f"POST {V1}/deliveries/{{scheduled_post_id}}/remove"},
    }),
    # Settings → Channels' Disconnect: the API only, its data goes with it.
    "DELETE /api/accounts/{connection_id}": frozenset({f"DELETE {V1}/accounts/{{connection_id}}"}),
    # Settings → Notifications: the email and Telegram switches.
    "PUT /api/notification-preferences": frozenset({"update_notification_settings"}),
    # The Help menu's Report a bug / Request a feature and the Feedback modal; its
    # screenshots and video stay the web's (an upload flow of its own).
    "POST /api/support/tickets": frozenset({"send_feedback"}),
    # Account data.
    "POST /api/accounts/{connection_id}/data/refresh": frozenset({"preflight_import", "start_import"}),
    # The account page's "Refresh writing profile", one service.
    "POST /api/accounts/{connection_id}/voice/refresh": frozenset({"refresh_voice_profile"}),
    # A new board for a Pin's board_id.
    "POST /api/accounts/pinterest/{connection_id}/boards": frozenset({"create_account_choice"}),
    # Settings.
    **_manual(**{
        "PUT /api/creator-settings": {"update_instructions"},
        # The account page: instructions, the writing-profile switch, bio, profile text, posting language.
        "PUT /api/accounts/{connection_id}/settings": {"update_instructions"},
        # The account's slots (its page) and finisher (the composer).
        "PUT /api/accounts/{connection_id}/slots": {"update_publish_settings"},
        "PUT /api/accounts/{connection_id}/slots/enabled": {"update_publish_settings"},
        "PUT /api/accounts/{connection_id}/publish-prefs": {"update_publish_settings"},
        # The composer's Repeat and Auto-plug.
        "PUT /api/posts/{post_id}/repeat": {"set_repeat"},
        "DELETE /api/posts/{post_id}/repeat": {"set_repeat"},
        "PUT /api/posts/{post_id}/auto-plug": {"set_auto_plug"},
        "POST /api/skills": {"save_skill"},
        "PUT /api/skills/{skill_id}": {"save_skill"},
        "DELETE /api/skills/{skill_id}": {"delete_skill"},
        # Settings → Elements.
        "POST /api/elements": {"save_element"},
        "PUT /api/elements/{item_id}": {"save_element"},
        "DELETE /api/elements/{item_id}": {"delete_element"},
        "POST /api/webhooks": {"create_webhook"},
        "PATCH /api/webhooks/{webhook_id}": {"update_webhook"},
        "DELETE /api/webhooks/{webhook_id}": {"delete_webhook"},
        "POST /api/webhooks/{webhook_id}/rotate-secret": {"rotate_webhook_secret"},
        "POST /api/webhooks/{webhook_id}/test": {"test_webhook"},
        # RSS feeds.
        "POST /api/feeds/preview": {"preview_feed"},
        "POST /api/feeds": {"create_feed"},
        "PATCH /api/feeds/{feed_id}": {"update_feed"},
        "POST /api/feeds/{feed_id}/check": {"check_feed"},
        "DELETE /api/feeds/{feed_id}": {"delete_feed"},
        # Settings → Connectors.
        "PATCH /api/tool-connectors/connections/{connection_id}": {"update_tool_connector"},
        "DELETE /api/tool-connectors/connections/{connection_id}": {"disconnect_tool_connector"},
    }),
}


def _each(reason: str, *keys: str) -> dict[str, str]:
    return dict.fromkeys(keys, reason)


_CONNECT = (
    "Connecting an account is an OAuth or token handshake in the user's browser; MCP and the API hand them "
    "get_connect_link."
)
_CHAT = (
    "The Postory Agent's own workspace (Home chat, Formatter, the composer's quick edit): an AI app is its own "
    "agent; what either makes is a draft (create_draft, update_draft)."
)
_PROVIDER = "A provider's signed callback to Postory, not a user's act."

#: One's own copy of Postory: the cloud's half serves it, the open edition has the link's own page.
_COPIES = {
    "/api/copy": "Not a person's: one's own copy of Postory talks to this server with its own key.",
} if edition.CLOUD else {
    "/api/cloud-link": "The key linking this copy to Postory Cloud, pasted by the person it belongs to: browser-only. "
                       "What the link gives (channels, AI, posts) every surface uses like the copy's own.",
}

#: Route families no operation carries, and why: ``METHOD /path`` one route,
#: a bare path every write at or under it.
NOT_AN_OPERATION: dict[str, str] = {
    **_COPIES,
    "/api/auth": (
        "Sign-in, the Postory account itself (name, password, deletion) and onboarding: the web session; a key or "
        "an AI app never signs in or changes who the account is."
    ),
    "/api/profile": "The account's own photo: who the account is, as its name under /api/auth.",
    "/api/local-ai": (
        "Sign-in to and logout from the local AI subscriptions: development only (404 elsewhere), browser-only by "
        "design — it hands the person a provider's sign-in page."
    ),
    "/api/promo": "Redeeming a credits code is money: the web session.",
    "/api/api-keys": "OUTSIDE_BOTH: minting or widening a key from a key or an AI app is a privilege escalation.",
    "/api/mcp/grants": "OUTSIDE_BOTH: the user's consent over AI apps; a connection cannot grant itself.",
    "/api/mcp/oauth": "OUTSIDE_BOTH: an AI app's OAuth consent, given by the user in the web session.",
    "/api/mcp/approvals": "The user's own yes or no on an AI app's proposal: the app cannot approve itself.",
    "/api/mcp/uploads": "The MCP upload card's own transport (MCP_ONLY attach_media_from_chat).",
    **_each(
        _CONNECT,
        "POST /api/accounts/x/callback", "POST /api/accounts/threads/callback",
        "POST /api/accounts/bluesky/auth-url", "POST /api/accounts/bluesky/callback",
        "POST /api/accounts/linkedin/callback", "POST /api/accounts/pinterest/callback",
        "POST /api/accounts/discord/callback",
        "/api/accounts/google_business", "/api/accounts/mastodon", "/api/accounts/meta",
        "/api/accounts/telegram", "/api/accounts/tiktok", "/api/accounts/youtube",
    ),
    **_each(
        "Finishes a connect whose first analysis failed (the connect's own step); a later refresh is start_import.",
        "POST /api/accounts/x/retry-analysis", "POST /api/accounts/threads/retry-analysis",
        "POST /api/accounts/bluesky/retry-analysis",
    ),
    "POST /api/posts/{post_id}/tiktok/{account_id}/confirm": (
        "TikTok's rules: the creator confirms each delivery in Postory's own signed-in web session, picking its "
        "creator choices there (privacy, comments, duet, stitch, disclosure) from a fresh creator-info read. So "
        "MCP and the API read no creator info and refuse those fields in network_settings (creator_preview): "
        "schedule_draft answers the screen's preview_url."
    ),
    **_each(_PROVIDER, "/api/webhooks/stripe", "/webhooks/stripe", "/api/webhooks/sendgrid", "/webhooks/sendgrid",
            "/api/meta"),
    "/api/telegram": (
        "Postory's notification bot: the user links it inside Telegram (its webhook is Telegram's); whether alerts "
        "go there is update_notification_settings' telegram_alerts."
    ),
    **_each(
        "Connecting a tool connector is an OAuth consent (or a pasted key) in the user's browser; MCP and the API "
        "hand them get_tool_connector_link.",
        "POST /api/tool-connectors/connections/start", "POST /api/tool-connectors/oauth/complete",
    ),
    **_each(
        "A changed tool list is re-read and approved by the user, who must see the change (tool poisoning); "
        "MCP and the API show it (list_tool_connectors review) and never approve it.",
        "POST /api/tool-connectors/connections/{connection_id}/approve-snapshot",
        "POST /api/tool-connectors/connections/{connection_id}/refresh-tools",
    ),
    "/internal/tool-connectors": (
        "OUTSIDE_BOTH: the agent-worker's own HMAC-signed call to back's broker, no user's "
        "act; a user's connector is never callable through Postory's MCP or API (confused deputy)."
    ),
    "/internal/agent-network": (
        "The agent-worker's own HMAC-signed call to back, which holds the network keys the worker does not. What it "
        "does for the chat (read a channel's choices, make a board, edit a sent post) MCP and the API do themselves."
    ),
    "/api/unsubscribe": "An email's unsubscribe link, token-authorised.",
    "/api/public": "The public review page a client opens by its token (no user).",
    "/api/contact": "The contact form and support tickets reach Postory's team, not the user's content.",
    "/api/support/media": (
        "A report's screenshots and video, uploaded before it is sent: the web's own upload flow; MCP, the API "
        "and the chat send text reports (send_feedback)."
    ),
    "POST /api/videos/refit-prompt": (
        "The chat offer card's Edit: rewrites the offer's prompt for its changed references, storing and charging "
        "nothing. Over MCP and the API the caller writes the prompt itself and sends both to generate_video."
    ),
    "/api/free-tools/ai": (
        "The public site's free AI tools: text made for a visitor with no account, metered by day and "
        "stored nowhere. Over MCP and the API the caller writes its own text; Fix & Format is format_post."
    ),
    "/api/experiments": "Product telemetry (A/B exposures and goals).",
    "POST /api/blog/posts/{slug}/view": "Product telemetry (a blog post's view count).",
    f"{V1}/notifications": "The app's own notification bell (read, cleared); MCP and API clients get webhooks.",
    "POST /api/publish-tasks/failures/dismiss": "Hides the calendar's failure badge; the failed rows stay as they were.",
    **_each(_CHAT, "/api/sessions", "/api/chat-attachments", "/api/assistant", "/api/studio",
            "POST /api/posts/customize", "POST /api/posts/from-session", "POST /api/posts/session-shadow",
            "POST /api/showcase/{item_id}/use"),
}


class Gap(NamedTuple):
    capability: str
    owner: str  # the domain that builds the MCP tool and the /api/v1 route


_INT = "INTEGRATIONS"


def _gap(capability: str, *routes: str, owner: str = _INT) -> dict[str, Gap]:
    return dict.fromkeys(routes, Gap(capability, owner))


#: by-hand write route -> the capability no MCP tool or /api/v1 route has yet, and who builds it.
#: A new one goes here through :func:`_gap` until both halves exist.
MANUAL_GAP: dict[str, Gap] = {}

_GUARD = (
    "One feature, every surface: map it in MANUAL to the PARITY operation doing the same (building the MCP tool and /api/v1 "
    "route in this change if none does), or add a MANUAL_GAP entry naming the capability and its owner, or a "
    "NOT_AN_OPERATION entry with the reason it is no user capability."
)


def _manual_write_routes(app) -> set[str]:
    """Every "METHOD /path" write the app serves that names no public operation."""
    public = {id(route) for route in public_routes(app)}
    return {
        f"{method} {route.path_format}"
        for route in app.routes
        if isinstance(route, APIRoute) and id(route) not in public and not route.path_format.startswith(E2E)
        for method in route.methods & WRITES
    }


def _matches(key: str, route: str) -> bool:
    if " " in key:
        return key == route
    path = route.split(" ", 1)[1]
    return path == key or path.startswith(key + "/")


def _entries_for(route: str) -> list[str]:
    hits = [f"MANUAL {key}" for key in MANUAL if key == route]
    hits += [f"MANUAL_GAP {key}" for key in MANUAL_GAP if key == route]
    hits += [f"NOT_AN_OPERATION {key}" for key in NOT_AN_OPERATION if _matches(key, route)]
    return hits


def test_every_manual_write_route_is_placed_once(fastapi_app):
    placed = {route: _entries_for(route) for route in sorted(_manual_write_routes(fastapi_app))}
    missing = [route for route, hits in placed.items() if not hits]
    assert not missing, f"By-hand write routes with no operation, gap or reason: {missing}. {_GUARD}"
    twice = {route: hits for route, hits in placed.items() if len(hits) > 1}
    assert not twice, f"By-hand write routes placed more than once: {twice}"


def test_manual_names_real_operations():
    operations = set(PARITY) | set(MCP_ONLY) | set(REST_ONLY)
    for route, ops in MANUAL.items():
        assert ops, f"{route}: a MANUAL entry names at least one operation"
        assert ops <= operations, f"{route}: {sorted(ops - operations)} is no PARITY, MCP_ONLY or REST_ONLY operation"


def test_every_gap_and_reason_is_written():
    assert all(reason.strip() for reason in NOT_AN_OPERATION.values())
    for route, gap in MANUAL_GAP.items():
        assert gap.capability.strip(), route
        assert gap.owner == _INT, f"{route}: the MCP and API halves are INTEGRATIONS' (the chat half, AGENT's CHAT_GAP)"


def test_a_gap_entry_still_places_its_route(monkeypatch):
    """An entry made by ``_gap`` still places its route, once."""
    route = "DELETE /api/example/{example_id}"
    monkeypatch.setitem(MANUAL_GAP, route, _gap("An example capability.", route)[route])
    assert _entries_for(route) == [f"MANUAL_GAP {route}"]
