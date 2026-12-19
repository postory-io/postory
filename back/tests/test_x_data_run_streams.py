"""The run's record of WHICH streams it walks, from create to history row.

A refresh stamps ``result_json["streams"]`` at create (``refresh.start_refresh``:
``execute.refresh_streams``). The landing writes the per-stream outcomes into
the same column, and until 2026-09-11 it REPLACED it, destroying the selection
on every landing path. The history list never ships ``result_json``, so it had
only the counters left to guess from.

Two halves, both needed and neither sufficient alone:

* ``finalize_run`` MERGES, so the selection survives the outcomes;
* ``serialize_run`` carries ``streams`` in its BASE payload, so the history list
  has it without ``result_json``.
"""

from __future__ import annotations

import pytest

from app.services.x_data import read, runs
from tests.factories import make_credit_purchase, make_user, make_x_connection


@pytest.fixture()
def ctx(db):
    user = make_user(db)
    # A free plan grants 0 monthly credits, so the hold has to come from a
    # bought pack — exactly like a real free user's welcome grant.
    make_credit_purchase(db, user, amount_cents=1000)
    connection = make_x_connection(
        db, user, platform_user_id="111222333", platform_username="me_user"
    )
    return user, connection


def _run(db, user, connection, *, streams):
    return runs.create_run(
        db, connection=connection, actor=user, kind="refresh", enqueue=False,
        result_json={"streams": list(streams)},
    )


# --------------------------------------------------------------------------- #
# The selection survives the landing
# --------------------------------------------------------------------------- #
def test_landing_a_run_keeps_the_streams_it_was_created_for(db, ctx):
    """The defect, at its source: the outcomes must not erase the selection."""
    user, connection = ctx
    run = _run(db, user, connection, streams=("received_replies",))
    assert run.result_json["streams"] == ["received_replies"]

    runs.finalize_run(
        db, run.id, status="completed",
        result_json={"received_replies": {"stopped": "done", "pages": 1}},
    )
    db.refresh(run)

    assert run.result_json["streams"] == ["received_replies"], "the selection survived"
    assert run.result_json["received_replies"]["stopped"] == "done", "so did the outcome"


def test_every_landing_path_merges_not_just_the_happy_one(db, ctx):
    """Cancel and fetch_failed land through the same call; each one used to wipe
    the selection."""
    user, connection = ctx
    for status, error_code in (("cancelled", "cancelled"), ("failed", "fetch_failed")):
        run = _run(db, user, connection, streams=("received_replies",))
        runs.finalize_run(
            db, run.id, status=status, error_code=error_code,
            result_json={"received_replies": {"stopped": "failed"}},
        )
        db.refresh(run)
        assert run.result_json["streams"] == ["received_replies"], status


# --------------------------------------------------------------------------- #
# The history list's payload
# --------------------------------------------------------------------------- #
def test_streams_reach_the_list_payload_not_only_the_detail_route(db, ctx):
    """``result_json`` is detail-only by design, so the field has to be its own."""
    user, connection = ctx
    run = _run(db, user, connection, streams=("posts",))

    listed = read.serialize_run(run)
    assert listed["streams"] == ["posts"]
    assert "result_json" not in listed, "the list still never ships result_json"
    assert read.serialize_run(run, detail=True)["streams"] == ["posts"]


def test_a_row_that_cannot_say_returns_none_rather_than_guessing_both(db, ctx):
    """None is the client's cue to fall back to the counters. Claiming both
    would put a posts count on a replies-only row that predates the field."""
    user, connection = ctx
    run = _run(db, user, connection, streams=("posts",))

    run.result_json = {"posts": {"stopped": "target_met"}}
    assert read.serialize_run(run)["streams"] is None
    run.result_json = None
    assert read.serialize_run(run)["streams"] is None
    # Garbage is not a selection either.
    run.result_json = {"streams": "posts"}
    assert read.serialize_run(run)["streams"] is None
    run.result_json = {"streams": ["nonsense"]}
    assert read.serialize_run(run)["streams"] is None


def test_the_streams_are_always_in_drawer_order(db, ctx):
    """The array is rendered as a row of counts; posts come first there."""
    user, connection = ctx
    run = _run(db, user, connection, streams=("received_replies", "posts"))
    assert read.serialize_run(run)["streams"] == ["posts", "received_replies"]


