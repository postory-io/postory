"""Unit tests for the pure render helpers in `app/tasks/telegram_send.py`.

No DB, no network — these functions turn notification fields into a
`parse_mode=HTML` message. The load-bearing property (spec invariant 9): every
user- or platform-controlled string is `html_escape`d before it lands in the
HTML body. Telegram rejects malformed HTML with a 400, so an unescaped `<`
doesn't just render wrong — it silently kills the notification and burns five
retries. The `**P0**` cases below are that guard.

"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import app.tasks.telegram_send as ts
from app import edition


# Every type the backend can actually write, generated from the `upsert` call
# sites — the source of truth for the coverage guards below.
_CONTRACT_TYPES = json.loads(
    (Path(__file__).resolve().parents[1] / "contracts" / "notification_types.json")
    .read_text()
)
#: The types a sale writes: the cloud alone writes them, and only its copy of ``tasks/telegram_sale`` draws them.
_SALE_TYPES = frozenset({
    "balance_topup_failed", "ai_credits_purchase_failed", "credits_purchased", "auto_topup_failed",
    "auto_topup_paused_limit", "usage_limit_warning", "channels_paused", "channels_low_balance",
    "channels_ending", "plan_payment_failed", "plan_ended", "plan_gift_started", "plan_gift_ending",
    "trial_started", "plan_started", "plan_canceled",
})
_SELLS = edition.CLOUD
_cloud_only = pytest.mark.skipif(not _SELLS, reason="a sale's notification: the cloud's")


# --------------------------------------------------------------------------- #
# _platform_label / _platform_profile_url
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "platform,expected",
    [
        (None, None),
        ("x", "X"),
        ("TWITTER", "X"),        # case-insensitive lookup
        ("bluesky", "Bluesky"),
        ("linkedin", "LinkedIn"),
        ("youtube", "YouTube"),  # registry network_name
        ("mastodon", "Mastodon"),
        ("myspace", "myspace"),  # off the registry ⇒ passthrough
    ],
)
def test_platform_label(platform, expected):
    assert ts._platform_label(platform) == expected


@pytest.mark.parametrize(
    "platform,handle,expected",
    [
        ("threads", "janedoe", "https://www.threads.com/@janedoe"),
        ("x", "v", "https://x.com/v"),
        # A LinkedIn "handle" is the member's display name: /in/{name} is no profile.
        ("linkedin", "Jo Smith", None),
        ("mastodon", "v", None),  # no URL template
        (None, "v", None),        # no platform
        ("x", "", None),          # no handle
    ],
)
def test_platform_profile_url(platform, handle, expected):
    assert ts._platform_profile_url(platform, handle) == expected


# --------------------------------------------------------------------------- #
# _format_account_line
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "platform,username,expected",
    [
        (None, None, None),                    # Caller must not emit an empty 🔗 line
        ("mastodon", "bob", "@bob (Mastodon)"),  # No anchor for an unknown URL template
        (None, "bob", "@bob"),
        ("x", None, "X"),
    ],
)
def test_format_account_line_plain(platform, username, expected):
    assert ts._format_account_line(platform, username) == expected


def test_format_account_line_anchored_handle():
    """A known platform ⇒ tappable anchor; the leading @ is stripped exactly once."""
    assert (
        ts._format_account_line("x", "@janedoe")
        == '<a href="https://x.com/janedoe">@janedoe</a> (X)'
    )


def test_format_account_line_escapes_injection():
    """P0: a hostile handle must not smuggle raw markup into the anchor or the text."""
    out = ts._format_account_line("x", 'a"><script>x</script>')
    assert "<script>" not in out
    assert "</script>" not in out
    assert "&lt;script&gt;" in out


# --------------------------------------------------------------------------- #
# _format_message — header, body, escaping
# --------------------------------------------------------------------------- #
def test_format_message_unknown_type_uses_title():
    """Unknown type ⇒ 🔔 fallback with the escaped title as the header."""
    out = ts._format_message("Hi <x>", None, "totally_unknown")
    assert "🔔 <b>Hi &lt;x&gt;</b>" in out


def test_format_message_known_type_header_and_subline():
    out = ts._format_message("Something broke", "details", "post_failed")
    assert "⚠️ <b>Post failed</b>" in out
    assert "<b>Something broke</b>" in out       # title surfaced as a bold sub-line
    assert "details" in out


def test_format_message_escapes_body_not_header():
    """P0: the body is escaped, but the header's own <b> tags are not double-escaped."""
    out = ts._format_message("Title", "<b>evil</b>", "post_failed")
    assert "&lt;b&gt;evil&lt;/b&gt;" in out
    assert "<b>evil</b>" not in out
    assert "<b>Post failed</b>" in out


def test_format_message_account_label_escaped():
    """P0: the account label (an email) lands inside an <i> wrapper and is escaped."""
    out = ts._format_message("T", "b", "post_failed", account_label="<b>x</b>")
    assert "👤 <i>&lt;b&gt;x&lt;/b&gt;</i>" in out


def test_format_message_topup_header_is_state_neutral():
    """`balance_topup_failed` carries two opposite states — an expired checkout
    (abandoned, nothing charged) and a real decline — so the fixed header must not
    assert either. It read "Top-up failed" directly above "cancelled before
    payment. No charge was made.", 24h after the user closed the tab."""
    expired = ts._format_message(
        "Top-up not completed",
        "Your balance top-up was cancelled before payment. No charge was made.",
        "balance_topup_failed",
        data={"reason": "expired", "amount_cents": 1000},
    )
    assert "fail" not in expired.splitlines()[0].lower()
    assert "<b>Top-up not completed</b>" in expired  # the row's title says which

    declined = ts._format_message(
        "Top-up payment failed",
        "Your card was declined, so your balance wasn't topped up.",
        "balance_topup_failed",
        data={"reason": "declined", "amount_cents": 1000},
    )
    assert "<b>Top-up payment failed</b>" in declined


def test_type_icon_and_label_keys_match():
    """Drift guard: a type added to only one dict yields a mismatched header."""
    assert set(ts._TYPE_ICON) == set(ts._TYPE_LABEL)


@pytest.mark.parametrize(
    "notif_type", sorted(set(_CONTRACT_TYPES) - ts.NOT_PUSHED - (frozenset() if _SELLS else _SALE_TYPES)))
def test_every_contract_type_has_icon_label_and_cta(notif_type):
    """A type the backend writes but these dicts don't know is invisible: the
    header falls back to 🔔 and the CTA silently lands on /calendar instead of the
    page the notification is about."""
    assert notif_type in ts._TYPE_ICON
    assert notif_type in ts._TYPE_LABEL
    assert notif_type in ts._TYPE_CTA_PATH


def test_an_operators_money_alert_is_never_enqueued(monkeypatch):
    """It goes by email and stays in the bell; every other type still goes."""
    sent = []
    monkeypatch.setattr(ts.send_telegram_notification, "delay", lambda *a: sent.append(a[1]))
    ts.enqueue_notification("u", "admin_billing_alert", "Refund")
    ts.enqueue_notification("u", "credits_purchased", "Credits")
    assert sent == ["credits_purchased"]


# --------------------------------------------------------------------------- #
# _format_message — CTA routing
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "notif_type,path",
    [
        ("scheduled_reminder", "/calendar"),
        ("post_published", "/calendar?view=list"),
        ("post_failed", "/calendar?view=list"),
        # The wallet lands on the Credits hub. /settings/billing is invoice
        # history with no way to change a card, and /settings/subscription — where
        # this and the whole retired billing_* family used to point — no longer
        # exists. The twelve subscription-era billing_* types were dropped from
        # the maps; they now fall through to the default,
        # which is correct, because nothing produces them any more.
        pytest.param("balance_topup_failed", "/settings/billing", marks=_cloud_only),
        ("billing_payment_failed", "/calendar"),
        ("billing_cancel_confirmed", "/calendar"),
        pytest.param("usage_limit_warning", "/settings/billing?buy=credits", marks=_cloud_only),
        ("auto_run_issue", "/settings/billing?buy=credits" if _SELLS else "/accounts"),
        ("totally_unknown", "/calendar"),  # last-resort default
    ],
)
def test_format_message_cta_routing(monkeypatch, notif_type, path):
    monkeypatch.setattr(ts.settings, "frontend_url", "https://postory.io")
    out = ts._format_message("T", "b", notif_type)
    assert f'<a href="https://postory.io{path}">Open in Postory →</a>' in out


# --------------------------------------------------------------------------- #
# _format_message — the row's own data["cta"]
# --------------------------------------------------------------------------- #
def test_format_message_cta_prefers_stored_path(monkeypatch):
    """post_failed stores the exact post to fix; the type default is only a
    fallback. Note the `&` — Telegram's HTML parser rejects it unescaped, which
    would kill the message outright rather than just mis-link it."""
    monkeypatch.setattr(ts.settings, "frontend_url", "https://postory.io")
    out = ts._format_message(
        "T", "b", "post_failed", data={"cta": "/drafts?status=draft&focus=abc"}
    )
    assert (
        '<a href="https://postory.io/drafts?status=draft&amp;focus=abc">'
        "Open in Postory →</a>"
    ) in out


def test_connection_auth_uses_account_problem_label(monkeypatch):
    monkeypatch.setattr(ts.settings, "frontend_url", "https://postory.io")

    out = ts._format_message(
        "Reconnect X account",
        "Postory can no longer access @owner.",
        "auto_run_issue",
        data={"kind": "connection_auth", "cta": "/accounts"},
    )

    assert "<b>Account connection problem</b>" in out
    assert "Scheduled check problem" not in out


@_cloud_only
@pytest.mark.parametrize(
    "pct,header",
    [(80, "Approaching limit"), (95, "Approaching limit"), (100, "Out of credits")],
)
def test_usage_warning_header_follows_the_rows_pct(monkeypatch, pct, header):
    """One type covers both thresholds: at 100 % "Approaching limit"
    sat over "You have 0 credits remaining." The row's pct picks the header."""
    monkeypatch.setattr(ts.settings, "frontend_url", "https://postory.io")

    out = ts._format_message(
        "Credit balance update",
        "You have 0 credits remaining. Buy credits to keep requested actions running.",
        "usage_limit_warning",
        data={"pct": pct, "remaining": 0},
    )

    assert f"📊 <b>{header}</b>" in out
    other = {"Approaching limit", "Out of credits"} - {header}
    assert all(o not in out for o in other)


@_cloud_only
@pytest.mark.parametrize("data", [None, {}, {"pct": None}, {"pct": "100"}, {"pct": True}])
def test_usage_warning_header_without_a_numeric_pct_stays_approaching(monkeypatch, data):
    monkeypatch.setattr(ts.settings, "frontend_url", "https://postory.io")
    out = ts._format_message("Credit balance update", "body", "usage_limit_warning", data=data)
    assert "<b>Approaching limit</b>" in out


@pytest.mark.parametrize(
    "stored",
    [
        "https://evil.com/x",   # absolute URL
        "//evil.com/x",         # protocol-relative
        "javascript:alert(1)",  # scheme, no leading slash
        "/ok\" onmouseover=x",  # breaks out of the href attribute
        "/ok\\evil",            # backslash — treated as / by some clients
        "/ok\nsecond",          # control character
        "relative/path",        # no leading slash
        "",                     # empty
        123,                    # not a string
    ],
)
def test_format_message_cta_rejects_unsafe_stored_path(monkeypatch, stored):
    """P0: `data` is stored JSON. It may retarget the button within Postory,
    never off-origin, and never out of the attribute."""
    monkeypatch.setattr(ts.settings, "frontend_url", "https://postory.io")
    out = ts._format_message("T", "b", "post_failed", data={"cta": stored})
    assert '<a href="https://postory.io/calendar?view=list">Open in Postory →</a>' in out


def test_format_message_cta_stored_path_length_capped(monkeypatch):
    monkeypatch.setattr(ts.settings, "frontend_url", "https://postory.io")
    out = ts._format_message(
        "T", "b", "post_failed", data={"cta": "/drafts?q=" + "a" * 400}
    )
    assert '<a href="https://postory.io/calendar?view=list">Open in Postory →</a>' in out


@pytest.mark.parametrize(
    "frontend_url",
    ["", None],
)
def test_format_message_cta_unset_origin_falls_back_to_public(monkeypatch, frontend_url):
    """No configured origin: the CTA uses the public one."""
    monkeypatch.setattr(ts.settings, "frontend_url", frontend_url)
    out = ts._format_message("T", "b", "scheduled_reminder")
    assert f'<a href="{ts.settings.public_origin()}/calendar">Open in Postory →</a>' in out


@pytest.mark.parametrize("frontend_url", ["http://localhost:5590", "http://127.0.0.1:3000"])
def test_format_message_local_stack_names_itself_and_never_links_prod(monkeypatch, frontend_url):
    """A dev stack's message in a real chat must not read as production."""
    monkeypatch.setattr(ts.settings, "frontend_url", frontend_url)
    out = ts._format_message("T", "b", "scheduled_reminder")
    if edition.CLOUD:
        assert out.splitlines()[-1] == f"🧪 Local test stack, not postory.io: {frontend_url}/calendar"
    else:  # an installation of its own on this computer: its own address, as plain text
        assert out.splitlines()[-1] == f"Open in Postory: {frontend_url}/calendar"
    assert "https://postory.io" not in out and "<a href" not in out


def test_format_message_cta_trailing_slash_not_doubled(monkeypatch):
    monkeypatch.setattr(ts.settings, "frontend_url", "https://app.postory.io/")
    out = ts._format_message("T", "b", "scheduled_reminder")
    assert '<a href="https://app.postory.io/calendar">Open in Postory →</a>' in out


# --------------------------------------------------------------------------- #
# _format_message — full line order
# --------------------------------------------------------------------------- #
def test_format_message_line_order(monkeypatch):
    """Account label, social line, header, then body and CTA — in that exact order."""
    monkeypatch.setattr(ts.settings, "frontend_url", "https://postory.io")
    out = ts._format_message(
        "Title",
        "b",
        "post_failed",
        data={"social_connection_platform": "x", "social_connection_username": "h"},
        account_label="a@b.com",
    )
    lines = out.split("\n")
    assert lines[0] == "👤 <i>a@b.com</i>"
    assert lines[1] == '🔗 <a href="https://x.com/h">@h</a> (X)'
    assert lines[2] == "⚠️ <b>Post failed</b>"
    assert lines[-1] == '<a href="https://postory.io/calendar?view=list">Open in Postory →</a>'


# --------------------------------------------------------------------------- #
# _stored_external_url + the MCP publish rows (step 9)
# --------------------------------------------------------------------------- #
# The CTA button is same-origin by construction (`_stored_cta_path`). An AI-app
# publish row is the one thing that also carries an OFF-origin link — the
# permalink of the post that went out in the user's name — so the same hostility
# the CTA validator assumes applies to it: `data` is stored JSON, the value ends
# up in an href, and a tampered row must produce no link rather than a link
# somewhere unknown.
@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        123,
        "http://x.com/u/status/1",          # not https
        "javascript:alert(1)",               # hostile scheme
        "data:text/html,<script>x</script>",
        "//x.com/u/status/1",                # protocol-relative
        "https://notx.com/u/status/1",       # host merely ends in the suffix
        "https://x.com.evil.tld/u/status/1", # x.com as a label, not the host
        "https://evil.tld/?u=https://x.com", # X only in the query
        "https://x.com@evil.tld/status/1",   # userinfo trick
        "https://" + "a" * 400 + ".x.com/s", # over the length cap
        "http://www.threads.com/@jane/post/C1",       # Threads, not https
        "https://threads.com.evil.io/@jane/post/C1",  # threads.com as a label
        "https://evilthreads.net/@jane/post/C1",      # merely ends in threads.net
        "https://m.threads.com/@jane/post/C1",        # a subdomain not listed
        "https://bsky.app.evil.io/profile/j/post/3k", # bsky.app as a label
        "https://staging.bsky.app/profile/j/post/3k", # a bsky.app subdomain
        "https://bsky.social/profile/j/post/3k",      # Bluesky's PDS, not the app
        "https://threads.com@evil.tld/@jane/post/C1", # userinfo trick
    ],
)
def test_stored_external_url_rejects_everything_but_a_post_permalink(value):
    assert ts._stored_external_url(value) is None


@pytest.mark.parametrize(
    "host",
    ["x.com", "www.x.com", "twitter.com", "www.twitter.com", "X.com"],
)
def test_stored_external_url_accepts_the_x_hosts(host):
    url = f"https://{host}/jane/status/1234567890"
    assert ts._stored_external_url(url) == url


@pytest.mark.parametrize(
    "url,label",
    [
        ("https://x.com/jane/status/1234567890", "X"),
        ("https://www.threads.com/@jane/post/DQx1AbC", "Threads"),
        ("https://threads.com/@jane/post/DQx1AbC", "Threads"),
        ("https://www.threads.net/@jane/post/DQx1AbC", "Threads"),
        ("https://threads.net/@jane/post/DQx1AbC", "Threads"),
        ("https://bsky.app/profile/jane.bsky.social/post/3m5abcxyz", "Bluesky"),
        ("https://BSKY.app/profile/did:plc:abc/post/3m5abcxyz", "Bluesky"),
        ("https://www.linkedin.com/feed/update/urn:li:share:7123", "LinkedIn"),
    ],
)
def test_format_message_mcp_publish_names_the_permalinks_platform(monkeypatch, url, label):
    """The sent reply's own platform names the link: Threads and Bluesky too."""
    monkeypatch.setattr(ts.settings, "frontend_url", "https://postory.io")
    out = ts._format_message(
        "An AI app published to @jane", "b", "mcp_publish",
        data={"cta": "/drafts?focus=abc", "external_url": url},
    )
    assert out.split("\n")[-1] == f'<a href="{url}">View on {label} →</a>'
    assert out.split("\n")[-2] == (
        '<a href="https://postory.io/drafts?focus=abc">Open in Postory →</a>'
    )


def test_external_url_host_maps_mirror():
    """The renderer's host map and the producer's are one list (the web bell's
    copy, ``notificationVariant.tsx``, is held to it by its own test)."""
    from app.services.publish import notify

    assert {h: p.lower() for h, p in ts._EXTERNAL_URL_PLATFORMS.items()} == (
        notify.PERMALINK_PLATFORMS
    )


def test_format_message_mcp_publish_keeps_the_button_same_origin(monkeypatch):
    """The primary button is the post inside Postory; X is a second link."""
    monkeypatch.setattr(ts.settings, "frontend_url", "https://postory.io")
    out = ts._format_message(
        "An AI app published to @jane",
        "Claude published this post through Postory.",
        "mcp_publish",
        data={
            "cta": "/drafts?focus=11111111-1111-1111-1111-111111111111",
            "external_url": "https://x.com/jane/status/1234567890",
        },
    )
    assert "🤖 <b>AI app published</b>" in out
    assert (
        '<a href="https://postory.io/drafts?focus='
        '11111111-1111-1111-1111-111111111111">Open in Postory →</a>' in out
    )
    assert (
        '<a href="https://x.com/jane/status/1234567890">View on X →</a>'
        == out.split("\n")[-1]
    )


def test_format_message_mcp_publish_drops_a_hostile_external_url(monkeypatch):
    monkeypatch.setattr(ts.settings, "frontend_url", "https://postory.io")
    out = ts._format_message(
        "An AI app published to @jane",
        "b",
        "mcp_publish",
        data={"cta": "/calendar?view=list", "external_url": "https://evil.tld/phish"},
    )
    assert "evil.tld" not in out
    assert "View on" not in out
    assert out.split("\n")[-1] == (
        '<a href="https://postory.io/calendar?view=list">Open in Postory →</a>'
    )


def test_format_message_mcp_schedule_skipped_has_no_external_link(monkeypatch):
    """A delivery that never went out has no permalink to offer."""
    monkeypatch.setattr(ts.settings, "frontend_url", "https://postory.io")
    out = ts._format_message(
        "A scheduled AI-app post to @jane was not published",
        "b",
        "mcp_schedule_skipped",
        data={"cta": "/drafts?focus=22222222-2222-2222-2222-222222222222"},
    )
    assert "⚠️ <b>AI app post not published</b>" in out
    assert "View on X" not in out


@pytest.mark.parametrize(
    ("notif_type", "kind", "header"),
    [
        ("mcp_publish", "api_key", "Published with an API key"),
        ("mcp_schedule_skipped", "api_key", "API-key post not published"),
        ("mcp_approval_pending", "api_key", "API key needs your approval"),
        ("mcp_publish", "ai_app", "AI app published"),
        ("mcp_publish", None, "AI app published"),
    ],
)
def test_a_key_row_is_not_headed_as_an_ai_app(monkeypatch, notif_type, kind, header):
    """``data.client_kind`` (``mcp_client_names.identity_fields``) picks the header:
    a ``pst_`` key did it, not an AI app."""
    monkeypatch.setattr(ts.settings, "frontend_url", "https://postory.io")
    out = ts._format_message("t", "b", notif_type, data={"client_kind": kind})
    assert f"<b>{header}</b>" in out


def test_a_key_reply_is_not_headed_as_an_ai_app(monkeypatch):
    monkeypatch.setattr(ts.settings, "frontend_url", "https://postory.io")
    out = ts._format_message(
        "t", "b", "mcp_publish", data={"client_kind": "api_key", "reply_context": {"author_handle": "a"}}
    )
    assert "<b>Replied with an API key</b>" in out
