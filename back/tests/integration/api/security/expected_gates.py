"""Frozen auth-gate expectations for every route in the live FastAPI app.

Derived by introspecting `app.routes` (NOT hand-transcribed) and then diffed against the
route matrix in `` §94.5. Where the code and the
document disagree, the CODE is recorded here and the divergence is called out below —
§94.5 is documentation, `app.routes` is the product.

The ladder, most restrictive first:

  "active"   `get_current_active_user`  = get_current_user + is_email_verified (401)
                                          + status not in (banned, suspended) (403)
  "user"     `get_current_user`         = signature + `sub` is a UUID + the row exists.
                                          Banned/suspended/unverified callers pass.
  "api_key"  `require_api_key`, `require_copy_key` = a live `pst_` API key (Bearer only, never a cookie
                                          or a login JWT); the public /api/v1 routers
  "public"   no auth dependency at all
"""

from __future__ import annotations

from functools import lru_cache
from typing import TYPE_CHECKING

from app import edition

if edition.CLOUD:
    from tests.integration.api.security.expected_gates_cloud import (
        CLOUD_FIRST, CLOUD_GATES, CLOUD_LADDER, CLOUD_PUBLIC,
    )
else:
    def CLOUD_FIRST():
        return ()

    def CLOUD_LADDER():
        return ()

if TYPE_CHECKING:  # pragma: no cover - typing only
    from fastapi.routing import APIRoute

Gate = str  # "active" | "user" | "api_key" | "public", and the cloud's own


@lru_cache(maxsize=1)
def _ladder() -> tuple[tuple[object, Gate], ...]:
    """The auth dependencies, most restrictive first (the API key last: no route takes
    both a key and a login session).

    Imported lazily so that merely importing this module does not drag in `app.database`
    before `tests/conftest.py` has repointed the environment.
    """
    from app.api.api_key_auth import require_api_key, require_copy_key
    from app.api.deps import get_current_active_user, get_current_user

    return (
        *CLOUD_FIRST(),
        (get_current_active_user, "active"),
        (get_current_user, "user"),
        (require_api_key, "api_key"),
        (require_copy_key, "api_key"),  # the same gate, for a copy's key alone (/api/copy)
        *CLOUD_LADDER(),
    )


def transitive_dependencies(dependant) -> set[object]:
    """Every callable reachable from `route.dependant`, at any depth.

    Recursion is the whole point: `get_current_active_user` nests `get_current_user`, so a
    one-level scan of `route.dependant.dependencies` reports every normal route one rung too low.
    """
    found: set[object] = set()
    seen: set[int] = set()
    stack = [dependant]
    while stack:
        node = stack.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        for sub in node.dependencies:
            if sub.call is not None:
                found.add(sub.call)
            stack.append(sub)
    return found


def gate_for(route: "APIRoute") -> Gate:
    """The auth gate a route actually enforces, read off the live dependency graph."""
    calls = transitive_dependencies(route.dependant)
    for dependency, gate in _ladder():
        if dependency in calls:
            return gate
    return "public"


# Every (METHOD, path) the live app serves through an `APIRoute`, and the gate it enforces.
# Starlette's own `/docs`, `/redoc`, `/openapi.json` and `/docs/oauth2-redirect` are plain
# `Route` objects with no dependency graph and are deliberately out of scope.
EXPECTED_GATES: dict[tuple[str, str], Gate] = {
    # --- x_data.py (channel data — the account's Data page) ---
    # The owner's, enforced in the handler: a foreign connection 404s (``foreign_access``).
    ("GET", "/api/accounts/{connection_id}/data"): "active",
    ("GET", "/api/accounts/{connection_id}/data/content"): "active",
    ("GET", "/api/accounts/{connection_id}/data/runs"): "active",
    ("GET", "/api/accounts/{connection_id}/data/runs/{run_id}"): "active",
    ("POST", "/api/accounts/{connection_id}/data/refresh"): "active",
    # --- assistant.py ---
    ("POST", "/api/assistant/edit"): "active",
    # --- auth.py ---
    ("DELETE", "/api/auth/account"): "user",
    ("POST", "/api/auth/browser-handoff"): "active",
    # Public because this is the endpoint that creates the new browser session.
    # Compensating controls: 256-bit Redis ticket, 10-minute TTL, atomic GETDEL,
    # token-version binding, destination allowlist and per-IP rate limit.
    ("POST", "/api/auth/browser-handoff/exchange"): "public",
    ("PUT", "/api/auth/change-password"): "active",
    ("POST", "/api/auth/logout-all"): "active",
    ("POST", "/api/auth/forgot-password"): "public",
    ("POST", "/api/auth/google"): "public",
    ("POST", "/api/auth/login"): "public",
    ("GET", "/api/auth/me"): "user",
    ("GET", "/api/auth/onboarding-status"): "user",
    ("PATCH", "/api/auth/onboarding/flag/{flag}"): "user",
    ("POST", "/api/auth/onboarding/skip-all"): "user",
    # Undo of skip-all: writes only the caller's own checklist, like its twin.
    ("POST", "/api/auth/onboarding/show"): "user",
    ("PATCH", "/api/auth/onboarding/{step}"): "user",
    ("PATCH", "/api/auth/onboarding/{step}/skip"): "user",
    ("PATCH", "/api/auth/onboarding/{step}/unskip"): "user",
    # Onboarding intent (auth_onboarding.py): `user`
    # like the flag/goal/skip siblings — each writes only the caller's own
    # onboarding_checklist, and an unverified account still sees the journey.
    ("PUT", "/api/auth/profile"): "active",
    # Mails the caller's own address a confirmation link; only an account that
    # works unconfirmed has one to ask for (services/auth.send_confirmation).
    ("POST", "/api/auth/confirm-email"): "active",
    ("POST", "/api/auth/register"): "public",
    ("GET", "/api/auth/registration-status"): "public",
    ("POST", "/api/auth/resend-verification"): "public",
    ("POST", "/api/auth/reset-password"): "public",
    ("PUT", "/api/auth/set-password"): "active",
    ("GET", "/api/auth/verify-email/{token}"): "public",
    # The generic welcome completion. `active`: only a verified account can be
    # on /welcome, and the handler refuses to close the gate without a
    # SocialConnection owned by the caller.
    ("POST", "/api/auth/welcome-done"): "active",
    ("POST", "/api/auth/welcome-skip"): "active",
    # --- auth_x.py ---
    # "Continue with X" is a sign-in flow: these three run BEFORE any session
    # exists, so public is the only possible gate. What stands in for auth:
    # single-use Redis OAuth state, an HttpOnly per-state browser cookie
    # (login-CSRF binding), per-IP rate limits, and the callback can only mint a
    # session for the X account that consented.
    ("GET", "/api/auth/x/auth-url"): "public",
    ("POST", "/api/auth/x/callback"): "public",
    ("POST", "/api/auth/x/complete-signup"): "public",
    # Legacy alias of /api/auth/welcome-done kept for old clients. `user` (not
    # `active`) is fine: it only flips the caller's own onboarding flag, and
    # still refuses without a connected social account.
    ("POST", "/api/auth/x/welcome-done"): "user",
    # `user`: its callers are unverified by definition. The service admits only
    # a never-verified typed-address X account, caps changes per account and
    # mails the new address under the shared verification cooldown.
    ("PUT", "/api/auth/x/unverified-email"): "user",
    # --- connectors.py ---
    ("GET", "/api/accounts"): "active",
    ("POST", "/api/accounts/bluesky/auth-url"): "active",
    ("POST", "/api/accounts/bluesky/callback"): "active",
    ("GET", "/api/accounts/bluesky/detail"): "active",
    ("POST", "/api/accounts/bluesky/publish"): "active",
    ("POST", "/api/accounts/bluesky/retry-analysis"): "active",
    ("POST", "/api/accounts/mastodon/auth-url"): "active",
    ("POST", "/api/accounts/mastodon/callback"): "active",
    ("POST", "/api/accounts/telegram/connect"): "active",
    ("GET", "/api/accounts/telegram/connect/{token}"): "active",
    ("POST", "/api/accounts/telegram/connect/{token}/confirm"): "active",
    ("GET", "/api/accounts/facebook/auth-url"): "active",
    ("GET", "/api/accounts/instagram/auth-url"): "active",
    ("GET", "/api/accounts/linkedin/auth-url"): "active",
    ("POST", "/api/accounts/linkedin/callback"): "active",
    ("POST", "/api/accounts/linkedin/publish"): "active",
    ("GET", "/api/accounts/tiktok/auth-url"): "active",
    ("GET", "/api/accounts/tiktok/{connection_id}/creator"): "active",
    ("POST", "/api/accounts/tiktok/callback"): "active",
    ("GET", "/api/accounts/google_business/auth-url"): "active",
    ("POST", "/api/accounts/google_business/callback"): "active",
    ("POST", "/api/accounts/google_business/select"): "active",
    ("GET", "/api/accounts/youtube/auth-url"): "active",
    ("POST", "/api/accounts/youtube/callback"): "active",
    ("GET", "/api/accounts/snapchat/auth-url"): "active",
    ("POST", "/api/accounts/snapchat/callback"): "active",
    ("GET", "/api/accounts/pinterest/auth-url"): "active",
    ("POST", "/api/accounts/pinterest/callback"): "active",
    ("GET", "/api/accounts/pinterest/{connection_id}/boards"): "active",
    ("POST", "/api/accounts/pinterest/{connection_id}/boards"): "active",
    ("GET", "/api/accounts/discord/auth-url"): "active",
    ("POST", "/api/accounts/discord/callback"): "active",
    ("GET", "/api/accounts/discord/{connection_id}/channels"): "active",
    ("POST", "/api/accounts/meta/callback"): "active",
    ("POST", "/api/accounts/meta/select"): "active",
    ("GET", "/api/accounts/threads/auth-url"): "active",
    ("POST", "/api/accounts/threads/callback"): "active",
    ("GET", "/api/accounts/threads/detail"): "active",
    ("POST", "/api/accounts/threads/publish"): "active",
    ("POST", "/api/accounts/threads/retry-analysis"): "active",
    ("GET", "/api/accounts/x/auth-url"): "active",
    ("POST", "/api/accounts/x/callback"): "active",
    ("GET", "/api/accounts/x/detail"): "active",
    ("POST", "/api/accounts/x/publish"): "active",
    ("POST", "/api/accounts/x/retry-analysis"): "active",
    ("DELETE", "/api/accounts/{connection_id}"): "active",
    ("GET", "/api/accounts/{connection_id}/detail"): "active",
    ("GET", "/api/accounts/{connection_id}/settings"): "active",
    ("PUT", "/api/accounts/{connection_id}/settings"): "active",
    # --- account_voice.py --- the paid "Refresh style" (owner only, 404 otherwise)
    ("POST", "/api/accounts/{connection_id}/voice/refresh"): "active",
    # --- connection_publish_prefs.py --- an account's finisher (owner only, 404 otherwise)
    ("GET", "/api/accounts/{connection_id}/publish-prefs"): "active",
    ("PUT", "/api/accounts/{connection_id}/publish-prefs"): "active",
    # --- connection_slots.py --- an account's posting slots (owner only, 404 otherwise)
    ("GET", "/api/accounts/{connection_id}/slots"): "active",
    ("PUT", "/api/accounts/{connection_id}/slots"): "active",
    ("PUT", "/api/accounts/{connection_id}/slots/enabled"): "active",
    # --- mentions.py --- @-mention search for one account (owner only, 404 otherwise)
    ("GET", "/api/accounts/{connection_id}/mentions"): "active",
    # --- creator_settings.py ---
    ("GET", "/api/creator-settings"): "active",
    ("PUT", "/api/creator-settings"): "active",
    ("GET", "/api/local-ai/subscriptions"): "active",
    ("DELETE", "/api/local-ai/subscriptions/{provider}/login"): "active",
    ("GET", "/api/local-ai/subscriptions/{provider}/login"): "active",
    ("POST", "/api/local-ai/subscriptions/{provider}/login"): "active",
    ("POST", "/api/local-ai/subscriptions/{provider}/login/code"): "active",
    ("POST", "/api/local-ai/subscriptions/{provider}/logout"): "active",
    # The Ollama server's settings: signed in, then the owner alone where LOCAL_AI_FOR_OWNER_ALONE (403), 404 where it can't run.
    ("GET", "/api/local-ai/ollama"): "active",
    ("PUT", "/api/local-ai/ollama"): "active",
    ("POST", "/api/local-ai/ollama/models"): "active",
    # --- analytics.py ---
    # The /analytics page's read of this caller's own account (404 on a foreign
    # id): a live session and nothing more.
    ("GET", "/api/analytics/overview"): "active",
    # --- home.py ---
    # The start page's attention strip over this caller's own accounts and
    # posts: a live session and nothing more.
    ("GET", "/api/home/attention"): "active",
    # The start page band's facts, over this caller's own rows.
    ("GET", "/api/home/setup"): "active",
    # --- link_preview.py ---
    ("GET", "/api/link-preview"): "active",
    # --- mcp_oauth.py ---
    # Consent surface for MCP connectors. Both need a real login session; the
    # OAuth protocol endpoints themselves (/mcp/register|authorize|token)
    # live in the mounted Starlette sub-app and are out of APIRoute scope —
    # they are guarded by the SDK handlers + PKCE + the nginx register clamp.
    ("GET", "/api/mcp/oauth/txn/{txn_id}"): "active",
    ("POST", "/api/mcp/oauth/consent"): "active",
    # Human approval requires normal active login; MCP bearer tokens are rejected.
    ("GET", "/api/mcp/approvals"): "active",  # The owner's own pending proposals; no post text.
    ("GET", "/api/mcp/approvals/{proposal_id}"): "active",
    ("POST", "/api/mcp/approvals/{proposal_id}/decision"): "active",
    # --- mcp_grants.py ---
    # Settings → MCP. A normal login session only: these must NOT be reachable
    # with an MCP access token, or a connector could widen its own scopes or
    # disconnect another one. `get_current_active_user` rejects a `use:"mcp"`
    # JWT, which is what holds that.
    ("GET", "/api/mcp/grants"): "active",
    ("GET", "/api/mcp/grants/activity"): "active",  # User-owned audit data; MCP tokens are rejected.
    ("PATCH", "/api/mcp/grants/access"): "active",
    ("PATCH", "/api/mcp/grants/approval"): "active",  # Browser vs chat approval; MCP tokens are rejected.
    ("PATCH", "/api/mcp/grants/{grant_id}"): "active",
    ("PATCH", "/api/mcp/grants/{grant_id}/pause"): "active",  # Owner-only per-app pause; MCP tokens are rejected.
    ("POST", "/api/mcp/grants/prune"): "active",  # Owner-only: disconnects one app's superseded idle grants; MCP tokens are rejected.
    ("DELETE", "/api/mcp/grants/{grant_id}"): "active",
    # --- api_keys.py ---
    # AI apps → API keys: login session only, so a key or an MCP
    # token can never mint, widen or revoke a key.
    ("GET", "/api/api-keys"): "active",
    ("POST", "/api/api-keys"): "active",  # Shows the new key once; rate-limited 20/hour.
    ("POST", "/api/api-keys/{key_id}/rotate"): "active",  # Same grant, old secret 24 h; 20/hour.
    ("PATCH", "/api/api-keys/{key_id}"): "active",  # Edits the key's scopes, the caller's own keys only; 60/hour.
    ("DELETE", "/api/api-keys/{key_id}"): "active",  # Revokes the key's grant, cancels its queue.
    # --- webhooks.py --- (AI apps → Webhooks): login session only;
    # a key manages webhooks through /api/v1/webhooks, scoped by the key.
    ("GET", "/api/webhooks"): "active",
    ("POST", "/api/webhooks"): "active",  # Shows the signing secret once; 30/hour.
    ("PATCH", "/api/webhooks/{webhook_id}"): "active",
    ("DELETE", "/api/webhooks/{webhook_id}"): "active",
    ("POST", "/api/webhooks/{webhook_id}/rotate-secret"): "active",  # New secret once; 30/hour.
    ("POST", "/api/webhooks/{webhook_id}/test"): "active",  # One SSRF-guarded POST; 30/hour.
    ("GET", "/api/webhooks/{webhook_id}/deliveries"): "active",
    # --- feeds.py --- (Settings → Feeds): login session only; the
    # owner's rows, another user's feed is a 404.
    ("GET", "/api/feeds"): "active",
    ("POST", "/api/feeds"): "active",  # Fetches the URL (SSRF-guarded) and seeds it; 20/hour.
    ("POST", "/api/feeds/preview"): "active",  # One SSRF-guarded fetch, saves nothing; 30/hour.
    ("PATCH", "/api/feeds/{feed_id}"): "active",
    ("DELETE", "/api/feeds/{feed_id}"): "active",
    ("GET", "/api/feeds/{feed_id}"): "active",  # Read while a check's drafting runs; 1200/hour.
    ("POST", "/api/feeds/{feed_id}/check"): "active",  # One SSRF-guarded fetch now; 30/hour.
    ("GET", "/api/feeds/{feed_id}/entries"): "active",
    # --- images.py --- (AI images): login session only; the
    # owner's post and generations, another user's is a 404.
    ("GET", "/api/images/models"): "active",
    ("POST", "/api/images/generate"): "active",  # A paid model call in the worker; credit-checked; 30/hour.
    ("GET", "/api/images/generations/{generation_id}"): "active",
    # --- videos.py --- (AI videos): login session only; the owner's
    # generations, another user's is a 404.
    ("GET", "/api/videos/models"): "active",
    ("POST", "/api/videos/generate"): "active",  # A paid video model call in the worker; credit-checked; 4 at once.
    ("POST", "/api/videos/quote"): "active",  # Free: the price and frozen element reference set before Generate.
    ("POST", "/api/videos/refit-prompt"): "active",  # Free: an offer card's prompt fitted to changed references; a fast-model call, 20/minute.
    ("GET", "/api/videos/generations"): "active",  # the caller's own post videos
    ("GET", "/api/videos/generations/{generation_id}"): "active",
    ("POST", "/api/videos/upscale/options"): "active",  # Free: each upscaler's price for one of the caller's videos.
    ("POST", "/api/videos/upscale"): "active",  # A paid upscale (OpenRouter / fal) in the worker; credit-checked; 4 at once.
    ("POST", "/api/videos/change/options"): "active",  # Free: each changer's price for one of the caller's videos.
    # --- v1/ (the public API) ---
    # A pst_ key per route (`require_api_key`): Bearer only, no cookie, no login or
    # MCP JWT. Each runs one MCP operation through guard.run_guarded, so the
    # grant's scope, pause and revoke and the MCP rate limits hold per call.
    ("GET", "/api/v1/me"): "api_key",
    # Which emails and Telegram alerts the user gets: drafts scope.
    ("PATCH", "/api/v1/me/notifications"): "api_key",
    ("GET", "/api/v1/accounts"): "api_key",
    ("GET", "/api/v1/accounts/{connection_id}/slots"): "api_key",
    ("PUT", "/api/v1/accounts/{connection_id}/default"): "api_key",
    ("DELETE", "/api/v1/accounts/default"): "api_key",
    # Disconnect an account: publish scope, REST only.
    ("DELETE", "/api/v1/accounts/{connection_id}"): "api_key",
    ("GET", "/api/v1/drafts"): "api_key",
    ("GET", "/api/v1/drafts/{post_id}"): "api_key",
    ("GET", "/api/v1/deliveries"): "api_key",
    ("GET", "/api/v1/deliveries/published"): "api_key",
    ("GET", "/api/v1/deliveries/{task_id}"): "api_key",
    ("GET", "/api/v1/archive/summary"): "api_key",
    ("GET", "/api/v1/archive/posts"): "api_key",
    ("GET", "/api/v1/archive/replies"): "api_key",
    ("GET", "/api/v1/archive/received-replies"): "api_key",
    ("GET", "/api/v1/insights/performance"): "api_key",
    ("GET", "/api/v1/insights/post-stats"): "api_key",
    ("GET", "/api/v1/platforms/{platform}/rules"): "api_key",
    ("GET", "/api/v1/networks"): "api_key",
    ("GET", "/api/v1/imports"): "api_key",
    ("GET", "/api/v1/imports/{run_id}"): "api_key",
    # Writes: drafts-scope or publish-scope operations, same guard; a write
    # is stamped created_via api. Publishing now still needs the preflight's
    # confirmation token (POST /posts: "confirm": true); Idempotency-Key replays.
    ("POST", "/api/v1/drafts"): "api_key",
    ("PATCH", "/api/v1/drafts/{post_id}"): "api_key",
    ("DELETE", "/api/v1/drafts/{post_id}"): "api_key",
    ("POST", "/api/v1/drafts/{post_id}/archive"): "api_key",
    ("POST", "/api/v1/drafts/{post_id}/preview-link"): "api_key",
    ("DELETE", "/api/v1/drafts/{post_id}/preview-link"): "api_key",
    ("POST", "/api/v1/drafts/{post_id}/review-request"): "api_key",
    ("DELETE", "/api/v1/drafts/{post_id}/review-request"): "api_key",
    ("POST", "/api/v1/drafts/{post_id}/preflight"): "api_key",
    ("POST", "/api/v1/drafts/{post_id}/publish"): "api_key",
    ("POST", "/api/v1/drafts/{post_id}/schedule"): "api_key",
    ("POST", "/api/v1/posts"): "api_key",
    ("POST", "/api/v1/replies"): "api_key",
    ("POST", "/api/v1/deliveries/{scheduled_post_id}/reschedule"): "api_key",
    ("POST", "/api/v1/deliveries/{scheduled_post_id}/cancel"): "api_key",
    # A sent post's menu and the calendar's remove: publish scope; the deletes REST-only.
    ("POST", "/api/v1/posts/{post_id}/edit-on-network"): "api_key",
    ("POST", "/api/v1/posts/{post_id}/comment-on-network"): "api_key",
    ("POST", "/api/v1/posts/{post_id}/delete-from-network"): "api_key",
    ("POST", "/api/v1/deliveries/{scheduled_post_id}/remove"): "api_key",
    ("POST", "/api/v1/media"): "api_key",  # Presigned R2 PUT; MEDIA bucket.
    ("POST", "/api/v1/media/{media_id}/attach"): "api_key",
    ("POST", "/api/v1/drafts/{post_id}/media/from-url"): "api_key",
    ("POST", "/api/v1/drafts/{post_id}/media/from-library"): "api_key",  # A library file onto a draft part.
    ("GET", "/api/v1/media-library"): "api_key",
    ("POST", "/api/v1/media-library"): "api_key",  # Save an attachment to the library.
    # The Media page on /api/v1, same guard; deletes REST-only.
    ("PATCH", "/api/v1/media-library"): "api_key",
    ("POST", "/api/v1/media-library/folders"): "api_key",
    ("PATCH", "/api/v1/media-library/folders/{folder}"): "api_key",
    ("DELETE", "/api/v1/media-library/folders/{folder}"): "api_key",
    ("PATCH", "/api/v1/media-library/settings"): "api_key",
    ("POST", "/api/v1/media-library/upload"): "api_key",  # Presigned single PUT; MEDIA bucket.
    ("POST", "/api/v1/media-library/from-url"): "api_key",
    ("POST", "/api/v1/media-library/{asset_id}/read"): "api_key",
    ("POST", "/api/v1/media-library/{asset_id}/confirm"): "api_key",
    ("DELETE", "/api/v1/media-library/{asset_id}"): "api_key",
    ("POST", "/api/v1/media-library/delete"): "api_key",
    ("POST", "/api/v1/media-library/delete/preview"): "api_key",
    ("GET", "/api/v1/media-library/retention/preview"): "api_key",
    # A new board or other account choice: postory:publish.
    ("POST", "/api/v1/accounts/{connection_id}/choices/{field}"): "api_key",
    # AI images: the MCP generate_image / get_image_generation, same guard.
    ("POST", "/api/v1/images/quote"): "api_key",  # postory:drafts; prices only, mints the token.
    ("POST", "/api/v1/images"): "api_key",  # Spends credits: the quote's token after the user's yes.
    ("GET", "/api/v1/images/{generation_id}"): "api_key",
    # AI videos: the MCP generate_video / get_video_generation, same guard.
    ("POST", "/api/v1/videos/quote"): "api_key",  # postory:drafts; prices only, mints the token.
    ("POST", "/api/v1/videos"): "api_key",  # Spends credits: the quote's token after the user's yes.
    ("GET", "/api/v1/videos/{generation_id}"): "api_key",
    ("POST", "/api/v1/videos/upscale/quote"): "api_key",  # postory:drafts; each upscaler's price, mints the token.
    ("POST", "/api/v1/videos/upscale"): "api_key",  # Spends credits: the upscale quote's token after the user's yes.
    ("POST", "/api/v1/videos/change/quote"): "api_key",  # postory:drafts; each changer's price, mints the token.
    ("POST", "/api/v1/videos/change"): "api_key",  # Spends credits: the change quote's token after the user's yes.
    ("POST", "/api/v1/voices/quote"): "api_key",  # postory:drafts; which connected service makes a voice, mints the token.
    ("POST", "/api/v1/voices"): "api_key",  # Spends the user's own ElevenLabs / MiniMax credits: the quote's token after their yes.
    ("POST", "/api/v1/audio/edit"): "api_key",  # postory:drafts; the caller's own audio edited into its library, free.
    ("POST", "/api/v1/images/background"): "api_key",  # postory:drafts; the caller's own image on a background, into its library or its draft, free.
    ("POST", "/api/v1/videos/frame"): "api_key",  # postory:drafts; a still of the caller's own video into its library, free.
    ("POST", "/api/v1/videos/edit"): "api_key",  # postory:drafts; joins, trims or cuts the caller's own videos, free, no AI call.
    ("GET", "/api/v1/networks/{network}/connect-link"): "api_key",  # A link to Postory's connect page.
    ("DELETE", "/api/v1/drafts/{post_id}/media/{media_id}"): "api_key",
    # Webhooks: the MCP webhook tools, same guard; post.* events need
    # postory:read, reply.received and import.completed postory:data.
    ("GET", "/api/v1/webhooks"): "api_key",
    ("POST", "/api/v1/webhooks"): "api_key",
    ("GET", "/api/v1/webhooks/{webhook_id}"): "api_key",
    ("PATCH", "/api/v1/webhooks/{webhook_id}"): "api_key",
    ("DELETE", "/api/v1/webhooks/{webhook_id}"): "api_key",
    ("POST", "/api/v1/webhooks/{webhook_id}/test"): "api_key",
    ("POST", "/api/v1/webhooks/{webhook_id}/rotate-secret"): "api_key",
    ("GET", "/api/v1/webhooks/{webhook_id}/deliveries"): "api_key",
    # RSS feeds: the MCP feed tools, same guard; reads postory:read, writes
    # postory:drafts, arming auto-publish also postory:publish (`mcp/feed_ops.py`).
    ("GET", "/api/v1/feeds"): "api_key",
    ("POST", "/api/v1/feeds"): "api_key",  # Fetches the URL; 20/h per user.
    ("POST", "/api/v1/feeds/preview"): "api_key",  # Fetches the URL, saves nothing; 30/h per user.
    ("GET", "/api/v1/feeds/{feed_id}"): "api_key",
    ("PATCH", "/api/v1/feeds/{feed_id}"): "api_key",
    ("POST", "/api/v1/feeds/{feed_id}/check"): "api_key",  # Fetches the feed; 30/h per user.
    ("DELETE", "/api/v1/feeds/{feed_id}"): "api_key",
    ("PATCH", "/api/v1/drafts/{post_id}/media/{media_id}"): "api_key",  # Alt text.
    # (the API and MCP expose the same operations): the MCP tools that
    # had no route, each its tool's own scope, class, bucket and credits.
    ("POST", "/api/v1/drafts/bulk"): "api_key",  # bulk_drafts: 1-10 drafts.
    ("POST", "/api/v1/deliveries/bulk"): "api_key",  # bulk_deliveries: publish scope.
    ("GET", "/api/v1/archive/search/posts"): "api_key",  # postory:data, SEARCH bucket.
    ("GET", "/api/v1/archive/search/replies"): "api_key",
    ("GET", "/api/v1/archive/search/replies-by-parent"): "api_key",
    ("GET", "/api/v1/archive/media/{post_id:path}"): "api_key",  # SSRF-guarded image fetch.
    ("GET", "/api/v1/replies-to-answer"): "api_key",
    ("GET", "/api/v1/insights/voice-profile"): "api_key",
    # The writing-profile rebuild: a quote, then a 1-credit start with its token; postory:import.
    ("POST", "/api/v1/insights/voice-profile/quote"): "api_key",
    ("POST", "/api/v1/insights/voice-profile/refresh"): "api_key",
    ("GET", "/api/v1/mentions"): "api_key",
    ("POST", "/api/v1/imports/quote"): "api_key",  # postory:import; prices only.
    ("POST", "/api/v1/imports"): "api_key",  # Spends credits: the quote's token or mode update.
    ("POST", "/api/v1/imports/{run_id}/cancel"): "api_key",
    ("PATCH", "/api/v1/imports/settings"): "api_key",
    # AI post generation: its options, a run, its answer.
    ("GET", "/api/v1/generation-options"): "api_key",
    ("PATCH", "/api/v1/generation-options/defaults"): "api_key",
    ("POST", "/api/v1/generations"): "api_key",
    ("GET", "/api/v1/generations/{generation_id}"): "api_key",
    # The label tools: the user's own post labels (list_labels, save_label, delete_label).
    ("GET", "/api/v1/labels"): "api_key",
    ("POST", "/api/v1/labels"): "api_key",
    ("PATCH", "/api/v1/labels/{label}"): "api_key",
    ("DELETE", "/api/v1/labels/{label}"): "api_key",
    # The set tools: the user's Sets (list_sets, save_set, delete_set).
    ("GET", "/api/v1/sets"): "api_key",
    ("POST", "/api/v1/sets"): "api_key",
    ("PATCH", "/api/v1/sets/{set}"): "api_key",
    ("DELETE", "/api/v1/sets/{set}"): "api_key",
    # The skill tools: the user's own skills (list_skills, save_skill, delete_skill).
    ("GET", "/api/v1/skills"): "api_key",
    ("GET", "/api/v1/skills/{skill}"): "api_key",
    ("POST", "/api/v1/skills"): "api_key",
    ("PATCH", "/api/v1/skills/{skill}"): "api_key",
    ("DELETE", "/api/v1/skills/{skill}"): "api_key",
    # The tool-connector tools: the user's own connections to outside services, managed only.
    ("GET", "/api/v1/tool-connectors"): "api_key",
    ("GET", "/api/v1/tool-connectors/activity"): "api_key",
    ("GET", "/api/v1/tool-connectors/link/{slug}"): "api_key",
    ("PATCH", "/api/v1/tool-connectors/{connection_id}"): "api_key",
    ("DELETE", "/api/v1/tool-connectors/{connection_id}"): "api_key",
    # The Elements tools: the user's own items (list_elements, save_element, delete_element).
    ("GET", "/api/v1/elements"): "api_key",
    ("GET", "/api/v1/elements/{item}"): "api_key",
    ("POST", "/api/v1/elements"): "api_key",
    ("PATCH", "/api/v1/elements/{item}"): "api_key",
    ("DELETE", "/api/v1/elements/{item}"): "api_key",
    # Restore and duplicate a draft; the AI instructions.
    ("POST", "/api/v1/drafts/{post_id}/restore"): "api_key",
    ("POST", "/api/v1/drafts/{post_id}/duplicate"): "api_key",
    ("GET", "/api/v1/instructions"): "api_key",
    ("PATCH", "/api/v1/instructions"): "api_key",
    # Format a draft or a text by the user's format rules (3 credits on a change).
    ("POST", "/api/v1/posts/{post_id}/format"): "api_key",
    ("POST", "/api/v1/format"): "api_key",
    # One account's slots and finisher (the write: postory:publish).
    ("GET", "/api/v1/accounts/{connection_id}/publish-settings"): "api_key",
    ("PATCH", "/api/v1/accounts/{connection_id}/publish-settings"): "api_key",
    # A post's repeat and Auto-plug (postory:publish).
    ("PUT", "/api/v1/drafts/{post_id}/repeat"): "api_key",
    ("DELETE", "/api/v1/drafts/{post_id}/repeat"): "api_key",
    ("PUT", "/api/v1/drafts/{post_id}/auto-plug"): "api_key",
    # The public API's OpenAPI document: static, no user data; 60/minute per IP.
    # See PUBLIC_ALLOWLIST.
    ("GET", "/api/v1/openapi.json"): "public",
    # --- mcp_uploads.py ---
    # The MCP upload card, called from the AI host's iframe with no
    # login: auth is the card's upload token (Bearer, one draft part, 1 h,
    # hashed in Redis), re-checked against the grant on every call — no user
    # dependency, so "public" by this ladder. See PUBLIC_ALLOWLIST.
    ("POST", "/api/mcp/uploads"): "public",
    ("GET", "/api/mcp/uploads"): "public",
    ("DELETE", "/api/mcp/uploads/{media_id}"): "public",
    # --- platform_deletions.py --- (the web's delete-from-platform
    # dialog; login session only, so an API key or MCP token never reaches it)
    ("GET", "/api/posts/{post_id}/platform-deletions"): "active",
    # post_chat_links.py: the caller's own post by a Postory link or id, and their chats that hold it (404 otherwise).
    ("GET", "/api/posts/resolve-link"): "active",
    ("GET", "/api/posts/{post_id}/attached"): "active",
    ("GET", "/api/posts/{post_id}/chats"): "active",
    ("POST", "/api/posts/{post_id}/delete-from-platform"): "active",
    # and the live post's text edited there (edit_published)
    ("POST", "/api/posts/{post_id}/edit-on-platform"): "active",
    ("POST", "/api/posts/{post_id}/comment-on-platform"): "active",
    ("POST", "/api/posts/{post_id}/stop-comment"): "active",
    # what of a post going out still waits, read and stopped (publish/stop_waiting)
    ("GET", "/api/posts/{post_id}/waiting-deliveries"): "active",
    ("POST", "/api/posts/{post_id}/stop-waiting"): "active",
    # --- post_repeat.py --- (a repeating series is set from the web
    # only; login session, so an API key or MCP token never reaches it)
    ("GET", "/api/posts/{post_id}/repeat"): "active",
    ("PUT", "/api/posts/{post_id}/repeat"): "active",
    ("DELETE", "/api/posts/{post_id}/repeat"): "active",
    # --- media.py ---
    ("GET", "/api/posts/{post_id}/media"): "active",
    ("PUT", "/api/posts/{post_id}/media/reorder"): "active",
    ("PUT", "/api/posts/{post_id}/media/{media_id}/picture"): "active",
    ("POST", "/api/posts/{post_id}/media/upload"): "active",
    ("DELETE", "/api/posts/{post_id}/media/{media_id}"): "active",
    ("POST", "/api/posts/{post_id}/media/{media_id}/confirm"): "active",
    ("PATCH", "/api/posts/{post_id}/media/{media_id}"): "active",  # the alt text
    # --- media_library.py --- (the caller's own library)
    ("GET", "/api/media-library"): "active",
    ("POST", "/api/media-library"): "active",
    ("GET", "/api/media-library/folders"): "active",  # the caller's own folder tree
    ("GET", "/api/media-library/folders/counts"): "active",  # the caller's own files per folder
    ("POST", "/api/media-library/folders"): "active",
    ("PATCH", "/api/media-library/folders/{folder_id}"): "active",  # rename the caller's own folder
    ("DELETE", "/api/media-library/folders/{folder_id}"): "active",  # the caller's own folder; files kept
    ("POST", "/api/media-library/move"): "active",  # organise the caller's own files
    ("POST", "/api/media-library/reorder"): "active",
    # Standalone uploads need the same active-user gate as composer uploads.
    ("GET", "/api/media-library/retention"): "active",  # the caller's own auto-delete periods
    ("GET", "/api/media-library/retention/preview"): "active",
    ("PUT", "/api/media-library/retention"): "active",
    ("GET", "/api/media-library/settings"): "active",  # the caller's own default folder
    ("PATCH", "/api/media-library/settings"): "active",  # a folder of the caller's only
    ("POST", "/api/media-library/delete/preview"): "active",
    ("GET", "/api/media-library/{asset_id}/parts"): "active",  # owned upload reservation
    ("POST", "/api/media-library/upload"): "active",
    ("POST", "/api/media-library/{asset_id}/confirm"): "active",
    ("POST", "/api/media-library/{asset_id}/frame"): "active",  # Save frame's fallback: the caller's own video's still into its library; 20/minute.
    ("POST", "/api/media-library/{asset_id}/frame/image"): "active",  # Save frame's Download fallback: the still as an image, saved nowhere; 20/minute.
    ("POST", "/api/media-library/backdrop"): "active",  # the caller's own image on a background; 30/minute.
    ("GET", "/api/media-library/backdrop/{image_id}"): "active",  # what the caller's framed image was made from
    # Our own six ready-made pictures, the same for everyone. See PUBLIC_ALLOWLIST.
    ("GET", "/api/media-library/backdrop-presets/{name}.jpg"): "public",
    ("DELETE", "/api/media-library/{asset_id}"): "active",
    ("POST", "/api/media-library/delete"): "active",  # bulk delete, the caller's own files
    ("GET", "/api/media-library/{asset_id}"): "active",  # the caller's own file in full; another's 404
    ("PATCH", "/api/media-library/{asset_id}"): "active",  # a library file's alt
    ("POST", "/api/posts/{post_id}/media/from-library"): "active",
    # --- chat_attachments.py --- (chat photos: the caller's own, like composer uploads)
    ("POST", "/api/chat-attachments/upload"): "active",
    ("POST", "/api/chat-attachments/{attachment_id}/confirm"): "active",
    ("POST", "/api/chat-attachments/{attachment_id}/frame"): "active",  # Save frame's fallback: the caller's own chat video, decoded; 20/minute.
    ("DELETE", "/api/chat-attachments/{attachment_id}"): "active",
    ("POST", "/api/chat-attachments/delete/preview"): "active",  # What Delete everywhere takes: the caller's own files' impact.
    ("GET", "/api/chat-attachments/{attachment_id}/text"): "active",  # The caller's own chat document's read text.
    ("POST", "/api/chat-attachments/{attachment_id}/attach"): "active",
    ("POST", "/api/chat-attachments/{attachment_id}/replace"): "active",
    # --- chat_attachments_library.py --- (a library image into the chat, a chat photo into the library)
    ("POST", "/api/chat-attachments/from-library"): "active",
    ("POST", "/api/chat-attachments/{attachment_id}/save-to-library"): "active",
    # --- notification_preferences.py ---
    ("GET", "/api/notification-preferences"): "active",
    ("PUT", "/api/notification-preferences"): "active",
    # --- notifications.py ---
    ("GET", "/api/v1/notifications"): "active",
    ("POST", "/api/v1/notifications/delete"): "active",
    ("POST", "/api/v1/notifications/mark-read"): "active",
    ("GET", "/api/v1/notifications/recent"): "active",
    ("GET", "/api/v1/notifications/unread-count"): "active",
    # --- calendar_history.py ---
    ("GET", "/api/v1/calendar/history/publications"): "active",
    # --- post_labels.py --- the user's labels and a post's labels (owner only, 404 otherwise)
    ("GET", "/api/post-labels"): "active",
    ("POST", "/api/post-labels"): "active",
    ("PATCH", "/api/post-labels/{label_id}"): "active",
    ("DELETE", "/api/post-labels/{label_id}"): "active",
    # Sets.
    ("GET", "/api/sets"): "active",
    ("POST", "/api/sets"): "active",
    ("PATCH", "/api/sets/{set_id}"): "active",
    ("DELETE", "/api/sets/{set_id}"): "active",
    ("POST", "/api/sets/{set_id}/draft"): "active",
    ("PUT", "/api/posts/{post_id}/labels"): "active",
    ("PUT", "/api/posts/{post_id}/labels/{label_id}"): "active",
    ("DELETE", "/api/posts/{post_id}/labels/{label_id}"): "active",
    # TikTok confirmation uses the creator's web session. Only the media pull uses a scoped signature.
    ("GET", "/api/posts/tiktok-media/{delivery_id}/{media_id}"): "public",
    ("HEAD", "/api/posts/tiktok-media/{delivery_id}/{media_id}"): "public",
    # --- posts.py ---
    ("DELETE", "/api/posts"): "active",
    ("GET", "/api/posts"): "active",
    ("POST", "/api/posts"): "active",
    ("POST", "/api/posts/from-session"): "active",
    ("POST", "/api/posts/session-shadow"): "active",
    ("DELETE", "/api/posts/{post_id}"): "active",
    ("GET", "/api/posts/{post_id}"): "active",
    ("PUT", "/api/posts/{post_id}"): "active",
    ("PUT", "/api/posts/{post_id}/auto-plug"): "active",  # Auto-plug: the caller's own post, login session.
    ("POST", "/api/posts/{post_id}/duplicate"): "active",
    ("PATCH", "/api/posts/{post_id}/status"): "active",
    ("POST", "/api/posts/{post_id}/unschedule"): "active",
    # --- skills.py --- a user's saved instructions, owner-filtered
    ("GET", "/api/skills"): "active",
    ("POST", "/api/skills"): "active",
    ("GET", "/api/skills/{id_or_slug}"): "active",
    ("PUT", "/api/skills/{skill_id}"): "active",
    ("DELETE", "/api/skills/{skill_id}"): "active",
    # --- elements.py --- a user's saved texts and images, owner-filtered like skills
    ("GET", "/api/elements"): "active",
    ("POST", "/api/elements"): "active",
    ("PUT", "/api/elements/{item_id}"): "active",
    ("DELETE", "/api/elements/{item_id}"): "active",
    # --- tool_connectors.py --- Settings → Connectors, the user's own
    # connections, owner-filtered; start/complete/refresh call the user-named server through
    # the pinned outbound layer (30/hour, 60/hour).
    ("GET", "/api/tool-connectors/catalog"): "active",
    ("GET", "/api/tool-connectors/connections"): "active",
    ("GET", "/api/tool-connectors/connections/{connection_id}"): "active",
    ("POST", "/api/tool-connectors/connections/start"): "active",
    ("POST", "/api/tool-connectors/oauth/complete"): "active",
    ("PATCH", "/api/tool-connectors/connections/{connection_id}"): "active",
    ("POST", "/api/tool-connectors/connections/{connection_id}/approve-snapshot"): "active",
    ("POST", "/api/tool-connectors/connections/{connection_id}/refresh-tools"): "active",
    ("DELETE", "/api/tool-connectors/connections/{connection_id}"): "active",
    ("GET", "/api/tool-connectors/activity"): "active",
    # Our OAuth client-ID metadata document (CIMD): a static public JSON naming our
    # redirect URI, read by an authorization server. See PUBLIC_ALLOWLIST.
    ("GET", "/api/tool-connectors/client-metadata.json"): "public",
    # --- tool_connectors_internal.py --- the broker: the agent-worker's
    # HMAC-signed calls inside the Docker network; nginx 404s /internal/ on every public host.
    # See PUBLIC_ALLOWLIST.
    ("POST", "/internal/tool-connectors/call"): "public",
    ("POST", "/internal/tool-connectors/approve"): "public",
    # --- agent_network_internal.py --- the chat's network calls, signed and unreachable the same way.
    ("POST", "/internal/agent-network"): "public",
    # posts_plan.py: what the saved post sends to an account (owner only, 404 otherwise)
    ("GET", "/api/posts/{post_id}/delivery-plan"): "active",
    # --- post_share_links.py + public_share.py ---
    # The owner reads, makes and revokes a post's preview link on the login session.
    ("GET", "/api/posts/{post_id}/share-link"): "active",
    ("POST", "/api/posts/{post_id}/share-link"): "active",
    ("DELETE", "/api/posts/{post_id}/share-link"): "active",
    # The /p/<token> page reads it with no login. See PUBLIC_ALLOWLIST.
    ("GET", "/api/public/share/{token}"): "public",
    # --- chat_share_links.py + public_chat.py ---
    # The owner reads, makes and revokes a chat's public link; a read-only viewer never can.
    ("GET", "/api/sessions/{session_id}/share-link"): "active",
    ("POST", "/api/sessions/{session_id}/share-link"): "active",
    ("DELETE", "/api/sessions/{session_id}/share-link"): "active",
    # The /share/<token> page reads it with no login. See PUBLIC_ALLOWLIST.
    ("GET", "/api/public/chat/{token}"): "public",
    # --- post_review.py + public_review.py ---
    # The owner reads, makes and revokes a draft's client review on the login session.
    ("GET", "/api/posts/{post_id}/review-request"): "active",
    ("POST", "/api/posts/{post_id}/review-request"): "active",
    ("DELETE", "/api/posts/{post_id}/review-request"): "active",
    # The /r/<token> page reads, comments and decides with no login. See PUBLIC_ALLOWLIST.
    ("GET", "/api/public/review/{token}"): "public",
    ("POST", "/api/public/review/{token}/comments"): "public",
    ("POST", "/api/public/review/{token}/decision"): "public",
    # --- profile.py ---
    # The caller's own photo, gated as their name (PUT /api/auth/profile).
    ("DELETE", "/api/profile/avatar"): "active",
    ("PUT", "/api/profile/avatar"): "active",
    # --- publish_tasks.py ---
    ("POST", "/api/publish-tasks/"): "active",
    ("POST", "/api/publish-tasks/batch"): "active",
    ("GET", "/api/publish-tasks/failures"): "active",
    ("POST", "/api/publish-tasks/failures/dismiss"): "active",
    ("GET", "/api/publish-tasks/status"): "active",
    # --- networks.py ---
    ("GET", "/api/networks"): "user",  # Network registry: static rules, no account data; unverified users read it.
    # --- references.py ---
    ("GET", "/api/references"): "public",
    # --- scheduled_posts.py (+ scheduled_posts_actions.py: /re-arm, /publish-now) ---
    ("GET", "/api/v1/scheduled-posts"): "active",
    ("GET", "/api/v1/scheduled-posts/"): "active",
    ("POST", "/api/v1/scheduled-posts/"): "active",
    ("PUT", "/api/v1/scheduled-posts/plans/{post_id}"): "active",
    # Badge counts over the caller's own rows — same gate as the list.
    ("GET", "/api/v1/scheduled-posts/counts"): "active",
    ("GET", "/api/v1/scheduled-posts/status/failed"): "active",
    # Re-queues the caller's own failed deliveries after a reconnect.
    ("POST", "/api/v1/scheduled-posts/re-arm"): "active",
    ("DELETE", "/api/v1/scheduled-posts/{scheduled_post_id}"): "active",
    ("GET", "/api/v1/scheduled-posts/{scheduled_post_id}"): "active",
    ("PATCH", "/api/v1/scheduled-posts/{scheduled_post_id}"): "active",
    ("POST", "/api/v1/scheduled-posts/{scheduled_post_id}/publish-now"): "active",
    # scheduled_post_stats.py: one delivery's saved counts (owner only, 404 otherwise)
    ("GET", "/api/v1/scheduled-posts/{scheduled_post_id}/stats"): "active",
    # --- sessions.py ---
    ("GET", "/api/sessions"): "active",
    ("POST", "/api/sessions"): "active",
    ("GET", "/api/sessions/active-task"): "active",
    ("DELETE", "/api/sessions/{session_id}"): "active",
    ("GET", "/api/sessions/{session_id}"): "active",
    ("POST", "/api/sessions/{session_id}/messages"): "active",
    ("DELETE", "/api/sessions/{session_id}/posts/{post_id}"): "active",
    ("PUT", "/api/sessions/{session_id}/posts/{post_id}"): "active",
    ("DELETE", "/api/sessions/{session_id}/posts/{post_id}/archived"): "active",
    ("POST", "/api/sessions/{session_id}/posts/{post_id}/restore"): "active",
    ("POST", "/api/sessions/{session_id}/posts/{post_id}/fit"): "active",
    ("POST", "/api/sessions/{session_id}/select-post"): "active",
    ("POST", "/api/sessions/{session_id}/archive-offers/{offer_id}/dismiss"): "active",
    ("POST", "/api/sessions/{session_id}/reply-offers/{offer_id}/dismiss"): "active",
    ("POST", "/api/sessions/{session_id}/settings-changes/{offer_id}/undo"): "active",  # A settings card's Undo.
    ("PUT", "/api/sessions/{session_id}/accounts"): "active",  # The chat's accounts: own session only.
    ("POST", "/api/sessions/{session_id}/setup-changes/{offer_id}/undo"): "active",  # A setup card's own Undo.
    ("GET", "/api/sessions/{session_id}/task"): "active",
    ("POST", "/api/sessions/{session_id}/task/cancel"): "active",
    ("GET", "/api/sessions/{session_id}/plan"): "active",  # The Plan tab: own accounts' week.
    ("GET", "/api/sessions/{session_id}/posts/{post_id}/queue-time"): "active",  # A card's Queue time: own session, post, accounts.
    ("GET", "/api/sessions/{session_id}/tool-sources/{call_id}"): "active",  # A tool chip's content: own session only, else 404.
    ("GET", "/api/sessions/{session_id}/tool-sources/{call_id}/widget"): "active",  # The card a connector draws of it: the same.
    ("GET", "/api/sessions/{session_id}/media-refs"): "active",  # A reply's media refs resolved: own session only, else 404.
    ("POST", "/api/sessions/{session_id}/media-refs/save"): "active",  # A reply's connector file saved to Media: own session only, else 404.
    # --- studio.py ---
    ("GET", "/api/studio/projects"): "active",
    ("PATCH", "/api/studio/ai-projects/{session_id}/title"): "active",
    # --- meta_callbacks.py --- Meta deauthorize / data deletion: signed_request only
    ("POST", "/api/meta/data-deletion"): "public",
    ("GET", "/api/meta/data-deletion/status"): "public",
    ("POST", "/api/meta/deauthorize"): "public",
    # --- telegram.py ---
    ("DELETE", "/api/telegram"): "active",
    ("POST", "/api/telegram/link"): "active",
    ("GET", "/api/telegram/status"): "active",
    ("POST", "/api/telegram/test"): "active",
    ("POST", "/api/telegram/webhook/{secret_path}"): "public",
    # --- main.py ---
    ("GET", "/"): "public",
    ("GET", "/api/oauth/bluesky/client-metadata.json"): "public",
    ("GET", "/api/oauth/bluesky/jwks.json"): "public",
    ("GET", "/health"): "public",
}
if edition.CLOUD:
    EXPECTED_GATES.update(CLOUD_GATES)
else:
    # --- cloud_link.py --- this copy's link to Postory Cloud: the signed-in user's own.
    EXPECTED_GATES.update({
        (method, "/api/cloud-link" + path): "active"
        for method, path in (("GET", ""), ("POST", ""), ("PATCH", ""), ("DELETE", ""), ("POST", "/sync"))
    })

# The Planner -> Calendar rename left the OLD API prefix mounted for one release
# (see app/main.py), so the live route table serves each of these routes twice. They are the SAME endpoints with the SAME gate, so the legacy entries are
# derived rather than hand-copied — hand-copying is how the two prefixes would drift
# into different gates. Delete this block in the same commit that drops the legacy
# mount, and this file goes back to being a flat literal.
_LEGACY_API_PREFIXES = (
    ("/api/v1/calendar", "/api/v1/planner"),
)
for _method, _path in list(EXPECTED_GATES):
    for _canonical, _legacy in _LEGACY_API_PREFIXES:
        # A whole segment only: `/api/v1/calendar` and nothing that merely starts like it.
        if _path == _canonical or _path.startswith(_canonical + "/"):
            EXPECTED_GATES[(_method, _legacy + _path[len(_canonical):])] = EXPECTED_GATES[
                (_method, _path)
            ]
            break

# The unauthenticated surface. Any addition here is a deliberate review event: say beside it why the route can take
# no login and what limits it instead.
PUBLIC_ALLOWLIST: frozenset[str] = frozenset(
    {
        "/api/media-library/backdrop-presets/{name}.jpg",  # our own ready-made backgrounds, the same for everyone
        "/",
        "/api/auth/forgot-password",
        "/api/auth/browser-handoff/exchange",
        "/api/auth/google",
        "/api/auth/login",
        "/api/auth/register",
        "/api/auth/registration-status",
        "/api/auth/resend-verification",
        "/api/auth/reset-password",
        "/api/auth/verify-email/{token}",
        "/api/auth/x/auth-url",
        "/api/auth/x/callback",
        "/api/auth/x/complete-signup",
        # The MCP upload card: its own upload token, see above.
        "/api/mcp/uploads",
        "/api/mcp/uploads/{media_id}",
        "/api/oauth/bluesky/client-metadata.json",
        "/api/oauth/bluesky/jwks.json",
        "/api/public/review/{token}",
        "/api/public/review/{token}/comments",
        "/api/public/review/{token}/decision",
        "/api/public/share/{token}",
        "/api/public/chat/{token}",
        "/api/posts/tiktok-media/{delivery_id}/{media_id}",
        "/api/references",
        # 2026-11-21, Meta callbacks (+2): Meta posts here when a
        # person removes a Meta app. Compensating control: the HMAC-SHA256
        # signed_request must verify against one of our app secrets (constant-time
        # compare) or the call is a 400 that touches nothing; it acts only on rows
        # whose platform_user_id the signed payload names; no user data is answered.
        "/api/meta/data-deletion",
        # 2026-11-21 (+1): the /data-deletion page's
        # status word for a code — it verifies the code's seal (HMAC with the
        # server secret), reads no row and answers only processed/unknown.
        "/api/meta/data-deletion/status",
        "/api/meta/deauthorize",
        "/api/telegram/webhook/{secret_path}",
        # 2026-12-02 (+1): our OAuth client-ID metadata
        # document. Static JSON built from settings (client name, our redirect
        # URI); reads no row, takes no input, holds no secret.
        "/api/tool-connectors/client-metadata.json",
        # 2026-12-02 (+2): the tool connectors broker. No user
        # session: the caller is our own agent-worker. Compensating controls: an
        # HMAC-SHA256 signature over timestamp.call_id.body under TOOL_BROKER_SECRET
        # (constant-time compare, 60 s skew, 503 without the secret); ids only in the
        # body, each verified in the DB (the chat is the user's, a turn of it is
        # running, the connection is active in it); a call_id runs once; nginx answers
        # 404 for /internal/ on postory.io and api.postory.io; out of the OpenAPI.
        "/internal/agent-network",
        "/internal/tool-connectors/approve",
        "/internal/tool-connectors/call",
        "/api/v1/openapi.json",
        "/health",
    }
)
if edition.CLOUD:
    PUBLIC_ALLOWLIST |= CLOUD_PUBLIC
