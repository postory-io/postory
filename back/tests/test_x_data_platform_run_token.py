"""A walk's own token stop marks a Threads connection, and an X one only where X is read with the account's own
token (the open edition; the cloud reads X through its data provider).

``platform_run.mark_token_expired`` reads the walk stop's CODE. The
targeted received-replies run whose OAuth 190 first exposed this (QA
2026-11-09) went with the import product; what stays here is
what X's walk stop does in each edition.
"""

from __future__ import annotations

import pytest

from app.services import x_read_capacity
from app.services.x_data import platform_run
from app.services.x_data.walk import StreamOutcome
from tests.factories import make_user, make_x_connection

pytestmark = pytest.mark.db


def test_an_x_connection_is_marked_from_a_walk_stop_only_where_its_token_reads(db):
    user = make_user(db)
    conn = make_x_connection(db, user, token_status="valid")
    failed = [StreamOutcome(
        stream="received_replies", status="failed", stop_reason="targeted_done",
        details={"walks": {"1": "token_expired"}},
    )]

    by_token = x_read_capacity.READS_WITH_ACCOUNT_TOKEN
    assert platform_run.failure_words(db, conn, failed, ("u", "u"))[0] == (
        "token_expired" if by_token else "fetch_failed")
    assert conn.token_status == ("expired" if by_token else "valid")
