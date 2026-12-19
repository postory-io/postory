"""`/health` says only that the process is alive.

It used to return `version`, `environment` and a timestamp to anyone who asked.
That is the fingerprint the 2026-07-28 API review used to confirm the Cloudflare
bypass: hitting the origin IP directly and getting `{"environment":
"production"}` back is what turns "some box answers on this address" into "this
is the Postory production origin" — no account, no auth, one request.

Nothing consumes the detail. Readiness waits read the status code and never the body, and no
compose file healthchecks it, so the liveness contract below is the whole
contract.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.integration

# Anything that identifies which deployment answered. Asserted as a denylist
# rather than by comparing the whole dict so that re-adding one under a new name
# still has to get past a reviewer.
FINGERPRINT_KEYS = {"environment", "version", "app_version", "env", "commit", "build"}


def test_health_still_reports_liveness(client):
    """The part every caller depends on, and the reason not to just delete it."""
    resp = client.get("/health")

    assert resp.status_code == 200
    assert resp.json()["status"] == "healthy"


def test_health_names_neither_the_environment_nor_the_version(client):
    body = client.get("/health").json()

    assert set(body) == {"status"}, f"/health grew a field: {sorted(body)}"
    assert not FINGERPRINT_KEYS & set(body)


def test_health_does_not_leak_the_environment_through_its_values(client):
    """A rename would slip past the key check above; the value would not.

    `settings.environment` is "test" under pytest, "development" locally and
    "production" on the box — so asserting the literal string never appears is
    the check that survives someone moving it to `{"status": "healthy (test)"}`.
    """
    from app.config import settings

    text = client.get("/health").text

    assert settings.environment not in text
    assert settings.app_version not in text
