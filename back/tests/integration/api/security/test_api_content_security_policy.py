"""Every API response carries a CSP, and exactly one relaxes it.

The API sent nosniff / X-Frame-Options / Referrer-Policy / Permissions-Policy
and no CSP at all, on either host, while the frontend served an enforcing one.
`GET /api/unsubscribe` returns HTML from this origin — the review traced every
interpolation in it and found none attacker-controlled, so this is not a fix for
a live injection. It is the net under the one API surface where an HTML bug
would actually execute.

The two properties worth pinning are opposite in direction:

* the strict policy reaches responses by default, including error responses,
  which is where a header set per-route always leaks;
* the unsubscribe page's own, looser policy survives the middleware. `sandbox`
  without `allow-forms` disables its confirm button, so a middleware that
  overwrote it would look like hardening and silently break the RFC 8058 flow.
"""

from __future__ import annotations

import pytest

from app.middleware.security_headers import API_CSP

pytestmark = pytest.mark.integration

CSP = "content-security-policy"


def test_the_policy_denies_script_frame_ancestors_and_sandboxes_the_response():
    """Read the directives, not the string — the whole value is the fix.

    `default-src 'none'` is what denies script (there is no script-src to fall
    back from), `frame-ancestors 'none'` stops the response being embedded, and
    `sandbox` is what makes an accidental HTML body inert rather than merely
    unstyled.
    """
    directives = {d.strip() for d in API_CSP.split(";") if d.strip()}

    assert "default-src 'none'" in directives
    assert "frame-ancestors 'none'" in directives
    assert "sandbox" in directives
    # A bare `sandbox` with no allow-* token is the point; `allow-scripts` would
    # undo it entirely.
    assert not any(d.startswith("sandbox ") for d in directives)


def test_an_error_response_is_covered_too(client):
    """404s and 4xx bodies come from exception handlers, not from a route.

    A CSP applied per-endpoint would miss every one of them, which is exactly
    the set of responses most likely to echo something back.
    """
    resp = client.get("/api/blog/posts/definitely-not-a-real-slug")

    assert resp.status_code == 404
    assert resp.headers[CSP] == API_CSP


def test_the_other_security_headers_did_not_regress(client):
    """The CSP was added alongside four headers that were already correct."""
    resp = client.get("/api/plans")

    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"
    assert resp.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert resp.headers["permissions-policy"] == "camera=(), microphone=(), geolocation=()"
