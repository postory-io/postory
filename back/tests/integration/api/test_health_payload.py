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


def test_health_reports_liveness_and_nothing_else(client):
    """The exact body: a new field, or an environment name inside the value, is a fingerprint."""
    resp = client.get("/health")

    assert resp.status_code == 200
    assert resp.json() == {"status": "healthy"}
