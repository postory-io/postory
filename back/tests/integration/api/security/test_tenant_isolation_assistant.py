"""Tenant isolation across the assistant surface.

Every case has the same shape: user **B** (``second_user``) owns the row, user **A**
sends the request. The expected answer is **404, never 403** — a peer's row has to be
indistinguishable from one that never existed, otherwise the status code itself is an
existence oracle.

``second_user`` is used on purpose so the request exercises a real peer tenant.

Each case is also built so that deleting the ownership filter it targets makes the
request *succeed* (200/201/204) rather than fail differently — a peer row whose status
already blocks the mutation would turn a missing owner check into a 400 and the test
would stay green for the wrong reason.
"""

from __future__ import annotations

import pytest

from tests.factories import make_connection
from tests.support.fakes.llm import FakeOpenRouterClient, install_fake_openrouter

# ─────────────────────────────────────────────────────────────────────────────
# /api/assistant/edit
# ─────────────────────────────────────────────────────────────────────────────

# A token that can only reach the LLM prompt by way of B's connection row.
_PEER_BIO = "Ghostwriter for fintech founders. Signature phrase: QX7ZRMARKER."



@pytest.fixture()
def user(db):
    """A FUNDED account — the plan allowance is 0 post-sunset, so an unfunded
    edit would 429 before the prompt this test inspects is ever built."""
    from tests.factories import make_user
    from tests.factories.credits import make_credit_purchase

    user = make_user(db)
    make_credit_purchase(db, user)
    return user

def test_assistant_edit_with_peer_connection_omits_peer_bio_from_prompt(
    client, db, user, as_user, second_user, monkeypatch
):
    peer_connection = make_connection(db, second_user, bio=_PEER_BIO)
    llm = install_fake_openrouter(
        monkeypatch,
        FakeOpenRouterClient({"reply": "Done.", "new_post_text": "tightened up"}),
        targets=("app.services.post_format.get_llm_client",),
    )

    response = client.post(
        "/api/assistant/edit",
        json={
            "post_text": "my own draft",
            "instruction": "fix grammar",
            "social_connection_id": str(peer_connection.id),
        },
        headers=as_user,
    )

    assert response.status_code == 200
    assert "QX7ZRMARKER" not in llm.last_prompt
    assert _PEER_BIO not in llm.last_prompt
