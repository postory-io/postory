"""An edit of one network's version of a post an X-only chat wrote
"for X and Threads".

The post goes to Threads through its targeted version (``per_connection_settings[id]``
with ``target: true``), not through the chat's accounts. ``network_edit`` read the chat's
accounts only, so "Rewrite only the Threads version" was refused as if the post had no
Threads version. Now it reads the post's accounts (``post_accounts``). No test
calls a model: the writer answers from ``responses``.
"""

from __future__ import annotations

import pytest

from app.agents.graph.pipeline.edit_planner_recovery import edit_planner_payload
from app.agents.graph.pipeline.edit_versions import refresh_edited_versions
from app.agents.graph.pipeline.edits import _run_edit_op
from app.agents.graph.pipeline.network_edit import VERSIONS_KEPT_KEY
from app.agents.graph.pipeline.post_accounts import post_accounts
from app.agents.graph.pipeline.schemas import EditOperation
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.services.sessions.post_updates import merge_post_update
from tests.support.fakes.graph import FakeCtx
from tests.test_graph_edit_polish import WRITER_SLUG, _pinned_model_config  # noqa: F401  (autouse fixture)
from tests.unit.agents.test_saved_entry_and_network_edit import LATER, _never, _no_style

X1, TH = "x-1", "threads-9"
SHARED = "Our bakery bakes sourdough every Friday, and the starter is ten years old. #sourdough"
THREADS_TEXT = "Sourdough Fridays at our bakery: a ten-year-old starter and a long queue by nine."


def _state(threads_version: bool = True) -> dict:
    """An X-only chat; its post goes to X and, as a targeted version, to Threads."""
    entry = {"target": True, **({"parts_override": [THREADS_TEXT]} if threads_version else {})}
    post = {"id": "p1", "post": SHARED, "parts": None, "model": WRITER_SLUG,
            "per_connection_settings": {TH: entry}}
    return {
        "mode": {"name": "Auto", "slug": "auto"},
        "social_connection_id": X1, "social_connection_platform": "x",
        "_social_connection_data": {"verified_type": None},
        "social_connection_ids": [X1],
        CONNECTED_ACCOUNTS_KEY: [{"id": X1, "platform": "x", "username": "me"},
                                 {"id": TH, "platform": "threads", "username": "me_th"}],
        "posts": [post],
    }


def _merged(ctx: FakeCtx) -> dict:
    return merge_post_update(ctx.state["posts"][0], ctx.state["_pending_update:p1"], LATER)


def test_the_post_goes_to_its_chat_account_and_its_targeted_one():
    state = _state()
    assert [(a[0], a[1]) for a in post_accounts(state, state["posts"][0])] == [(X1, "x"), (TH, "threads")]
    state["posts"][0]["per_connection_settings"][TH].pop("target")  # an entry with no mark is not an account
    assert [a[0] for a in post_accounts(state, state["posts"][0])] == [X1]


@pytest.mark.asyncio
@pytest.mark.parametrize("threads_version", [True, False])
async def test_a_threads_only_edit_changes_that_version_and_keeps_the_x_text(threads_version):
    shorter = "Sourdough Fridays: a ten-year-old starter."
    ctx = FakeCtx(_state(threads_version), responses=[f'{{"text": "{shorter}", "parts": null}}'])
    op = EditOperation(post_id="p1", op="rewrite", instruction="Rewrite only the Threads version shorter",
                       network="threads")

    result = await _run_edit_op(ctx, op, 0)

    assert result["success"] and result["kind"] == "updated"
    assert "Threads version only" in ctx.run_calls[0]["node_input"]
    assert (THREADS_TEXT if threads_version else SHARED) in ctx.run_calls[0]["node_input"]
    assert await refresh_edited_versions(ctx, write=_never, style=_no_style) == []
    assert ctx.state["_pending_update:p1"][VERSIONS_KEPT_KEY]
    merged = _merged(ctx)
    assert merged["post"] == SHARED  # the X text byte-identical
    assert merged["per_connection_settings"][TH] == {"target": True, "parts_override": [shorter]}
    assert merged["own_versions"] == [TH]
    assert set(merged["per_connection_settings"]) == {TH}  # still on both accounts, nothing else added


@pytest.mark.asyncio
@pytest.mark.parametrize("threads_version", [True, False])
async def test_an_x_edit_keeps_the_threads_version_and_its_account(threads_version):
    """Plan S4 D3 (was the main-network reading): "the X text more formal" is X's own
    version; the shared text and Threads stay as they were."""
    formal = "Our bakery bakes sourdough each Friday from a starter kept for ten years."
    ctx = FakeCtx(_state(threads_version), responses=[f'{{"text": "{formal}", "parts": null}}'])
    op = EditOperation(post_id="p1", op="rewrite", instruction="Make the X text more formal", network="x")

    assert (await _run_edit_op(ctx, op, 0))["success"]
    assert await refresh_edited_versions(ctx, write=_never, style=_no_style) == []
    merged = _merged(ctx)
    assert merged["post"] == SHARED
    assert merged["per_connection_settings"][X1] == {"parts_override": [formal]}
    assert merged["own_versions"] == [X1]
    th = {"target": True, **({"parts_override": [THREADS_TEXT]} if threads_version else {})}
    assert merged["per_connection_settings"][TH] == th


@pytest.mark.asyncio
async def test_a_network_the_post_goes_to_no_account_on_is_still_refused():
    ctx = FakeCtx(_state(), responses=['{"text": "never", "parts": null}'])
    op = EditOperation(post_id="p1", op="rewrite", instruction="Rewrite the Bluesky version", network="bluesky")

    result = await _run_edit_op(ctx, op, 0)

    assert not result["success"] and "no Bluesky account" in result["reason"]
    assert "_pending_update:p1" not in ctx.state and not ctx.run_calls


def test_the_planner_sees_the_posts_threads_version():
    payload = edit_planner_payload({**_state(), "_turn_message": "rewrite only the Threads version shorter"})
    assert "Networks this chat posts to: X only" in payload
    # A user with several accounts sees them by handle and id, one account per network too.
    assert "[1] goes to X @me, Threads @me_th" in payload
    assert f"[1] Threads @me_th version: {THREADS_TEXT}" in payload
    assert "- threads-9: Threads @me_th" in payload
