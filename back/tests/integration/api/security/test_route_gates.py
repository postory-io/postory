"""§94.12 S1-S3 — enumerative guards over the user-facing route table.

These tests inspect the user-facing routes at once.
They are structural, not request-driven: they read `app.routes`, `route.dependant` and
`limiter._route_limits` out of the running application, so they cannot be satisfied by a
handler that merely *looks* guarded.

S1  every route has a declared, justified gate     — catches a NEW ungated route
S2  the public surface is exactly §94.4's list     — catches a route going public
S3  every rate limit is declared AND live          — catches @limiter.limit above @router.*
"""

from __future__ import annotations

from fastapi.routing import APIRoute

from app import edition
from tests.integration.api.security.expected_gates import (
    EXPECTED_GATES,
    PUBLIC_ALLOWLIST,
    gate_for,
)

# `tests/integration/conftest.py` stamps everything below it with the `integration` marker,
# which is what binds application-opened sessions. None of these four tests touches the DB.

# The rate-limited endpoints of §94.8, keyed the way slowapi keys them:
# f"{endpoint.__module__}.{endpoint.__qualname__}", recorded at decoration time.
DECLARED_RATE_LIMITS = frozenset(
    {
        "app.api.routes.auth.register",
        # The shared post preview: one public read per IP (the token is the capability).
        "app.api.routes.public_share.get_shared_post",
        "app.api.routes.public_chat.get_shared_chat",
        # The client review: reads per IP; writes per token and per IP.
        "app.api.routes.public_review.get_review",
        "app.api.routes.public_review.post_review_comment",
        "app.api.routes.public_review.post_review_decision",
        "app.api.routes.api_keys.create_api_key",
        # Media library: each call is a server-side R2 copy, bounded like a presign.
        "app.api.routes.media_library.save_media_to_library",
        "app.api.routes.media_library.upload_library_media",
        "app.api.routes.chat_attachments.upload_chat_photo",
        "app.api.routes.chat_attachments.confirm_chat_photo",
        # Save frame's fallback: a video frame decoded (a second or two of CPU, a ranged storage read).
        "app.api.routes.chat_attachments.chat_video_frame",
        "app.api.routes.media_library.save_library_video_frame",
        "app.api.routes.media_library.library_video_frame_image",
        # Put on a background: two images decoded and drawn (a second or two of CPU).
        "app.api.routes.media_backdrops.put_image_on_background",
        "app.api.routes.chat_attachments.attach_chat_photo_to_post",
        "app.api.routes.chat_attachments.replace_with_chat_photo",
        "app.api.routes.chat_attachments_library.chat_photo_from_library",
        "app.api.routes.chat_attachments_library.save_chat_photo_to_library",
        "app.api.routes.media_library.attach_media_from_library",
        "app.api.routes.api_keys.rotate_api_key",
        "app.api.routes.api_keys.update_api_key",
        # AI apps → Webhooks: create and rotate show a secret, a test sends one POST.
        "app.api.routes.webhooks.create_webhook",
        # A new URL is looked up (DNS) on every change; the two connects wait on a server the caller names.
        "app.api.routes.webhooks.update_webhook",
        "app.api.routes.connectors_mastodon.auth_url",
        "app.api.routes.connectors.get_bluesky_oauth_url",
        "app.api.routes.webhooks.rotate_webhook_secret",
        "app.api.routes.webhooks.test_webhook",
        # Settings → Connectors: each calls a user-named server.
        "app.api.routes.tool_connectors.start_connection",
        "app.api.routes.tool_connectors.complete_oauth",
        "app.api.routes.tool_connectors.refresh_tools",
        # Settings → Feeds: each fetches a user-given URL (SSRF-guarded).
        "app.api.routes.feeds.preview_feed",
        "app.api.routes.feeds.create_feed",
        "app.api.routes.feeds.check_feed",
        # Read every few seconds while a check's drafting runs, bounded.
        "app.api.routes.feeds.get_feed",
        # AI images: each generate is a paid model call in the worker; 30/hour per account.
        "app.api.routes.images.generate_image",
        # AI videos: each generate is a paid video model call in the worker; 30/hour per account.
        "app.api.routes.videos.generate_video",
        "app.api.routes.videos.refit_video_prompt",
        # Upscale a video to 1080p: a paid upscaler call in the worker; 30/hour per account.
        "app.api.routes.videos.upscale_video",
        # Change in a video: a paid changer call in the worker; 30/hour per account.
        # Each call may send several platform DELETEs (a thread's parts).
        "app.api.routes.platform_deletions.delete_from_platform",
        "app.api.routes.platform_deletions.edit_on_platform",
        "app.api.routes.v1.get_public_openapi",
        "app.api.routes.auth.login",
        "app.api.routes.auth.google_auth",
        "app.api.routes.auth.forgot_password",
        "app.api.routes.auth.reset_password_route",
        "app.api.routes.auth.resend_verification",
        "app.api.routes.auth.confirm_email",
        "app.api.routes.auth.create_browser_handoff",
        "app.api.routes.auth.exchange_browser_handoff",
        # Settings → General: each photo is decoded and stored; per user.
        "app.api.routes.profile.put_avatar",
        # "Continue with X" — the whole surface is public (it mints the
        # session), so each endpoint is per-IP limited: 10/min on auth-url and
        # callback, 5/min on complete-signup.
        "app.api.routes.auth_x.x_auth_url",
        "app.api.routes.auth_x.x_login_callback",
        "app.api.routes.auth_x.x_complete_signup",
        "app.api.routes.auth_x.x_change_unverified_email",
        "app.api.routes.link_preview.get_link_preview",
        # Pre-payment address capture, one function (`build_capture_router`), so
        # slowapi registers ONE key for every funnel mounting it. 10/hour per ORDER TOKEN — buyers behind one NAT cannot
        # block each other; the per-address cooldown inside the handler is what
        # protects a third party's inbox.
        # The result-email resend, one function (`build_resend_router`): 3/hour per ORDER TOKEN; the per-address
        # cooldown inside the service protects a third party's inbox.
        "app.api.routes.connection_slots.update_posting_slots",
        "app.api.routes.connection_slots.update_posting_slots_enabled",
        # Typed as the user writes `@…`; an X lookup behind it costs a call.
        "app.api.routes.mentions.search_mentions",
        "app.api.routes.scheduled_posts.create_scheduled_posts",
        "app.api.routes.scheduled_posts_actions.publish_now",
        "app.api.routes.connection_publish_prefs.update_publish_prefs",
        # Bulk re-arm of one account's failed deliveries, offered right after a
        # reconnect. Each call re-queues every failed row on the connection, so
        # a loop here would re-dispatch a whole queue over and over.
        "app.api.routes.scheduled_posts_actions.re_arm_connection",
        # Provider-spend controls. Authenticated, so the limit is
        # not about bots — it bounds how fast one account can mint presigned R2
        # URLs it never confirms.
        # MCP OAuth consent: authenticated, but the flow starts from an
        # unauthenticated connector, so both are per-IP limited.
        "app.api.routes.mcp_oauth.get_mcp_oauth_txn",
        "app.api.routes.mcp_oauth.submit_mcp_oauth_consent",
        "app.api.routes.media.upload_media",
        # Auto-run schedule settings PUT: a cheap write behind a row lock, but
        # nobody legitimate toggles a schedule 30 times an hour.
        # Session creation. Authenticated, and keyed on the user like
        # the two below: creating a chat writes an ADK `sessions` row that nothing
        # used to prune, so the bound belongs on the account that owns the rows.
        "app.api.routes.sessions.create_session_route",
        # LLM spend. `/assistant/edit` carried no limit at all while
        # each request could fire up to three 8192-token completions. Keyed on the
        # user, like `create_run`, because the credits come out of an account.
        "app.api.routes.assistant.assistant_edit",
    }
)
if edition.CLOUD:
    from tests.integration.api.security.expected_gates_cloud import CLOUD_RATE_LIMITS

    DECLARED_RATE_LIMITS |= CLOUD_RATE_LIMITS
else:
    DECLARED_RATE_LIMITS |= {"app.api.routes.cloud_link.make_link", "app.api.routes.cloud_link.sync_now"}

def _api_routes(app) -> list[APIRoute]:
    return [
        r
        for r in app.routes
        if isinstance(r, APIRoute) and not r.path.startswith("/api/admin/")
    ]


def _live_gates(app) -> dict[tuple[str, str], str]:
    return {
        (method, route.path): gate_for(route)
        for route in _api_routes(app)
        for method in route.methods
    }


def test_every_route_declares_an_expected_gate(fastapi_app):
    live = _live_gates(fastapi_app)
    expected = {
        route: gate
        for route, gate in EXPECTED_GATES.items()
        if not route[1].startswith("/api/admin/")
    }

    undeclared = sorted(set(live) - set(expected))
    stale = sorted(set(expected) - set(live))
    wrong = sorted(k for k in set(live) & set(expected) if live[k] != expected[k])

    assert not (undeclared or stale or wrong), (
        "The live route table and EXPECTED_GATES have diverged.\n"
        + (
            "\nNEW ROUTES WITH NO DECLARED GATE — add each to EXPECTED_GATES in "
            "tests/integration/api/security/expected_gates.py and justify the gate you "
            "give it. A route that reaches production as 'public' by accident is the "
            "failure this test exists to stop:\n"
            + "\n".join(f"  {m} {p}  (currently gates as {live[(m, p)]!r})" for m, p in undeclared)
            if undeclared
            else ""
        )
        + (
            "\nDECLARED BUT NO LONGER SERVED — delete these from EXPECTED_GATES:\n"
            + "\n".join(f"  {m} {p}" for m, p in stale)
            if stale
            else ""
        )
        + (
            "\nGATE CHANGED — a route's auth dependency was swapped. Confirm this was "
            "intended, then update EXPECTED_GATES:\n"
            + "\n".join(
                f"  {m} {p}: declared {expected[(m, p)]!r}, now enforces {live[(m, p)]!r}"
                for m, p in wrong
            )
            if wrong
            else ""
        )
    )


def test_public_allowlist_is_exactly_the_unauthenticated_surface(fastapi_app):
    live_public = {path for (_method, path), gate in _live_gates(fastapi_app).items() if gate == "public"}
    expected_public = {
        path for path in PUBLIC_ALLOWLIST if not path.startswith("/api/admin/")
    }

    assert live_public == expected_public, (
        "The unauthenticated surface changed.\n"
        f"  newly public: {sorted(live_public - expected_public)}\n"
        f"  no longer public: {sorted(expected_public - live_public)}\n"
        "Adding a path to PUBLIC_ALLOWLIST is a deliberate security review, not a fixup."
    )


def test_declared_rate_limits_are_live(fastapi_app):
    limiter = fastapi_app.state.limiter

    # `__name__`, NOT `__qualname__`: slowapi keys `_route_limits` on
    # f"{func.__module__}.{func.__name__}", so a route defined inside a factory
    # (`_guest_email_capture.build_capture_router`) registers as
    # `...._guest_email_capture.capture_email` while its qualname carries a
    # `build_capture_router.<locals>.` infix. Keying on qualname silently
    # matched nothing for those routes, which dropped them out of the no-op
    # check below — the half of this test that catches an unlimited route.
    def _key(endpoint) -> str:
        return f"{endpoint.__module__}.{endpoint.__name__}"

    limited_endpoints = {
        _key(r.endpoint): r
        for r in _api_routes(fastapi_app)
        if _key(r.endpoint) in DECLARED_RATE_LIMITS
    }

    registered = set(limiter._route_limits)
    no_op = sorted(key for key, route in limited_endpoints.items() if not hasattr(route.endpoint, "__wrapped__"))

    assert registered == DECLARED_RATE_LIMITS and not no_op, (
        "Rate limiting drifted.\n"
        f"  limits dropped: {sorted(DECLARED_RATE_LIMITS - registered)}\n"
        f"  limits added (add to DECLARED_RATE_LIMITS): {sorted(registered - DECLARED_RATE_LIMITS)}\n"
        f"  registered but NOT wrapping the endpoint: {no_op}\n"
        "The last case is the silent one: @limiter.limit placed ABOVE @router.* registers "
        "the limit and decorates a function the router never sees, so the route runs "
        "unlimited. The decorator must sit BELOW @router.*."
    )
