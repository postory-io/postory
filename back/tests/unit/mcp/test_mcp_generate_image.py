"""``generate_image`` and ``get_image_generation``: the quote →
yes → start handshake, the charge only for a stored image, the short-balance
refusal with its buy link, a draft part or the media library (and its folder)
as the destination. ``generate.call_provider`` is patched and R2 is a dict;
the worker's task is run in the test (``jobs.run_generation``), never queued.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from fastmcp.exceptions import ToolError

from app.mcp import confirm_store, tools_images
from app.models.image_generation import ImageGeneration
from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia
from app.services.images import generate, jobs
from app.services.images.models import IMAGE_MODELS
from app.services.media_library_folders import create_folder
from tests.factories import make_credit_purchase, make_post, make_thread_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import encoded, error, store  # noqa: F401  (fixture imports)

pytestmark = pytest.mark.db

#: What an image is made with when the call names no model and the user chose none.
NANO = IMAGE_MODELS["google/gemini-nano-banana-3"]


@pytest.fixture()
def provider(monkeypatch):
    """``call_provider`` as a script; the worker task is captured, not queued,
    and the tool answers at once instead of waiting for it."""
    state = {"result": generate.ProviderImage(data=encoded("PNG", (64, 48)), cost_usd=Decimal("0.0391")),
             "calls": 0, "enqueued": []}

    def fake(prompt, model, aspect, **kw):
        state["calls"] += 1
        if isinstance(state["result"], Exception):
            raise state["result"]
        return state["result"]

    monkeypatch.setattr(generate, "call_provider", fake)
    monkeypatch.setattr("app.tasks.images.generate_image.delay",
                        lambda gid, **kw: state["enqueued"].append((gid, kw)))
    monkeypatch.setattr(tools_images, "WAIT_S", 0)
    return state


@pytest.fixture()
def writer(db, monkeypatch, fake_redis):
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    connection = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    as_caller(monkeypatch, db, user)
    return user, connection


def _charges(db, user):
    from app.models.credit_transaction import CreditTransaction

    db.expire_all()
    return db.query(CreditTransaction).filter(
        CreditTransaction.user_id == user.id, CreditTransaction.kind == "image").all()


async def _quote_and_start(**args):
    quote = await tools_images.generate_image(**args)
    assert quote["status"] == "quote" and quote["approval_status"] in ("yes_or_prior_ask", "not_required")
    started = await tools_images.generate_image(confirmation_token=quote["confirmation_token"])
    return quote, started


@pytest.mark.parametrize("sent_again", [None, "4:5", "16:9"])
async def test_a_sheet_keeps_its_own_shape_whatever_the_call_names(db, writer, provider, sent_again):
    """ChatGPT sends 4:5 beside Create character: the sheet is laid out 16:9, and either shape starts it."""
    quote = await tools_images.generate_image(prompt="Emma", skill="create-character", aspect_ratio="4:5")
    assert quote["aspect_ratio"] == "16:9"

    again = {"aspect_ratio": sent_again} if sent_again else {}
    started = await tools_images.generate_image(confirmation_token=quote["confirmation_token"], **again)
    assert started["status"] == "pending"
    db.expire_all()
    assert db.get(ImageGeneration, started["generation_id"]).aspect == "16:9"


async def test_a_tier_with_no_model_named_takes_the_first_model_that_draws_it(writer, provider):
    quote = await tools_images.generate_image(prompt="a lime on a desk", resolution="4K")

    assert (quote["model"]["id"], quote["resolution"]) == (NANO.id, "4K")


@pytest.mark.parametrize("transport,credential,source", [
    ("rest", "api_key", "api"), ("mcp", "api_key", "api"), ("mcp", "oauth", "mcp"),
])
async def test_image_worker_keeps_the_callers_transport(db, writer, provider, monkeypatch, transport, credential, source):
    from dataclasses import replace

    from app.mcp.auth import resolve_caller

    caller = replace(resolve_caller(), transport=transport, credential=credential)
    monkeypatch.setattr(tools_images, "resolve_caller", lambda: caller)
    _, started = await _quote_and_start(prompt="a lime on a desk")
    assert started["status"] == "pending"
    # No skill named: the worker picks those that fit.
    assert provider["enqueued"][0][1] == {"source": source, "auto_skills": True}


async def test_a_token_is_single_use_and_bound_to_its_request(db, writer, provider, store):
    user, connection = writer
    post = make_post(db, user, social_connection_id=connection.id)

    quote = await tools_images.generate_image(prompt="a lime", post_id=str(post.id))
    token = quote["confirmation_token"]
    with pytest.raises(ToolError) as raised:
        await tools_images.generate_image(confirmation_token=token, prompt="a lemon")
    assert error(raised)["code"] == "confirmation_mismatch"

    first = await tools_images.generate_image(confirmation_token=token)
    again = await tools_images.generate_image(confirmation_token=token)
    assert again["replayed"] is True and again["generation_id"] == first["generation_id"]
    assert len(provider["enqueued"]) == 1


async def test_a_replay_holds_the_grant_and_request_it_was_spent_for(db, writer, provider, store, monkeypatch):
    """A used token's replay answered another grant and another request."""
    user, connection = writer
    post = make_post(db, user, social_connection_id=connection.id)
    quote = await tools_images.generate_image(prompt="a lime", post_id=str(post.id))
    token = quote["confirmation_token"]
    first = await tools_images.generate_image(confirmation_token=token)

    # Another request beside the used token, while the record lives and once it is gone.
    with pytest.raises(ToolError) as raised:
        await tools_images.generate_image(confirmation_token=token, prompt="a lemon")
    assert error(raised)["code"] == "confirmation_mismatch"
    confirm_store._redis().delete(confirm_store._key(token))
    with pytest.raises(ToolError) as raised:
        await tools_images.generate_image(confirmation_token=token, prompt="a lemon")
    assert error(raised)["code"] == "confirmation_mismatch"
    # The same grant, the same request (or none) beside it: the replay, after the 10 minutes too.
    late = await tools_images.generate_image(confirmation_token=token, prompt="a lime")
    assert late["replayed"] is True and late["generation_id"] == first["generation_id"]

    # Another grant of the same user: a mismatch while the spent record lives, then expired.
    second = await tools_images.generate_image(prompt="a pear", post_id=str(post.id))
    await tools_images.generate_image(confirmation_token=second["confirmation_token"])
    from tests.unit.mcp._caller import as_caller

    as_caller(monkeypatch, db, user)
    with pytest.raises(ToolError) as raised:
        await tools_images.generate_image(confirmation_token=second["confirmation_token"])
    assert error(raised)["code"] == "confirmation_mismatch"
    with pytest.raises(ToolError) as raised:
        await tools_images.generate_image(confirmation_token=token)
    assert error(raised)["code"] == "confirmation_expired"
    assert len(provider["enqueued"]) == 2


async def test_an_expired_replay_compares_each_sent_field_with_what_was_spent(db, writer, provider, store, monkeypatch):
    """Once the record expired, the replay took the sent skill
    as the expected one, so any skill matched. Each sent field is held to the row; one
    the row does not keep (the skill) can no longer be verified and is refused."""
    from app.mcp import ratelimit

    monkeypatch.setattr(ratelimit, "take", lambda *a, **kw: None)  # many calls in one minute
    user, connection = writer
    post = make_post(db, user, social_connection_id=connection.id)
    other_post = make_post(db, user, social_connection_id=connection.id)
    quote = await tools_images.generate_image(prompt="a lime", post_id=str(post.id))
    token = quote["confirmation_token"]
    first = await tools_images.generate_image(confirmation_token=token)
    other_model = next(m for m in IMAGE_MODELS.values() if m.id != first["model"])
    other_resolution = next((r.id for r in NANO.resolutions if r.id != first["resolution"]), None)

    async def code(**sent):
        with pytest.raises(ToolError) as raised:
            await tools_images.generate_image(confirmation_token=token, **sent)
        return error(raised)["code"]

    # While the spent record lives: a skill the quote did not name is another request.
    assert await code(skill="Bright") == "confirmation_mismatch"
    confirm_store._redis().delete(confirm_store._key(token))

    # After it: a skill beside the token cannot be verified against the row.
    assert await code(skill="Bright") == "confirmation_mismatch"
    assert await code(prompt="a lime", skill="Bright") == "confirmation_mismatch"
    # Every other field is held to what the row stored.
    assert await code(prompt="a lemon") == "confirmation_mismatch"
    assert await code(model=other_model.id) == "confirmation_mismatch"
    assert await code(aspect_ratio="16:9") == "confirmation_mismatch"
    if other_resolution is not None:
        assert await code(resolution=other_resolution) == "confirmation_mismatch"
    assert await code(post_id=str(other_post.id)) == "confirmation_mismatch"
    # The same values, or none, beside it: the generation it made.
    for sent in ({}, {"prompt": "  a lime "}, {"model": first["model"]}, {"aspect_ratio": first["aspect_ratio"]},
                 {"resolution": first["resolution"]}, {"post_id": str(post.id)}):
        again = await tools_images.generate_image(confirmation_token=token, **sent)
        assert again["replayed"] is True and again["generation_id"] == first["generation_id"], sent
    assert len(provider["enqueued"]) == 1


async def test_a_draft_refusal_comes_before_any_token(db, writer, provider):
    user, connection = writer
    post = make_post(db, user, social_connection_id=connection.id, status="scheduled")
    with pytest.raises(ToolError) as raised:
        await tools_images.generate_image(prompt="a lime", post_id=str(post.id))
    assert error(raised)["code"] == "conflict"

    draft = make_post(db, user, social_connection_id=connection.id)
    with pytest.raises(ToolError) as raised:
        await tools_images.generate_image(prompt="a lime", post_id=str(draft.id), folder="x")
    assert error(raised)["code"] == "invalid_argument"


async def test_a_read_only_grant_cannot_generate_but_can_read(db, monkeypatch, fake_redis, provider):
    user = make_user(db)
    as_caller(monkeypatch, db, user, scopes=["postory:read"])
    with pytest.raises(ToolError) as raised:
        await tools_images.generate_image(prompt="a lime")
    assert error(raised)["code"] in {"insufficient_scope", "scope_required"}
    with pytest.raises(ToolError) as raised:
        await tools_images.get_image_generation(generation_id="00000000-0000-0000-0000-000000000000")
    assert error(raised)["code"] == "not_found"


async def test_a_sent_part_or_folder_is_held_to_the_quote(db, writer, provider, store, monkeypatch):
    """`part` and `folder` beside a token were never compared, so a
    start silently used the quoted ones. A difference is a mismatch before the token is
    spent; the same values (a library image's part 1) or none start it."""
    from app.mcp import ratelimit

    monkeypatch.setattr(ratelimit, "take", lambda *a, **kw: None)
    user, connection = writer
    launch = create_folder(db, user.id, None, "Launch")
    create_folder(db, user.id, None, "Other")
    db.commit()

    async def code(token, **sent):
        with pytest.raises(ToolError) as raised:
            await tools_images.generate_image(confirmation_token=token, **sent)
        return error(raised)["code"]

    # A library image in Launch.
    quote = await tools_images.generate_image(prompt="a lime", folder="Launch")
    token = quote["confirmation_token"]
    assert await code(token, folder="Other") == "confirmation_mismatch"
    assert await code(token, folder="root") == "confirmation_mismatch"
    assert await code(token, folder="nowhere") == "confirmation_mismatch"
    assert await code(token, part=2) == "confirmation_mismatch"
    assert confirm_store.peek(token).get("state") == "approved"  # not spent
    started = await tools_images.generate_image(confirmation_token=token, folder=str(launch.id), part=1)
    assert started["destination"]["folder"]["id"] == str(launch.id)
    again = await tools_images.generate_image(confirmation_token=token, folder="launch")
    assert again["replayed"] is True and again["generation_id"] == started["generation_id"]

    # A library image at the root: `root` matches, a folder does not.
    root = await tools_images.generate_image(prompt="a pear")
    assert await code(root["confirmation_token"], folder="Launch") == "confirmation_mismatch"
    assert (await tools_images.generate_image(confirmation_token=root["confirmation_token"], folder="root"))["generation_id"]

    # A draft's part 2: another part or any folder is a mismatch.
    post = make_thread_post(db, user, social_connection_id=connection.id, parts=["one", "two", "three"])
    on_draft = await tools_images.generate_image(prompt="a plum", post_id=str(post.id), part=2)
    token = on_draft["confirmation_token"]
    assert await code(token, part=3) == "confirmation_mismatch"
    assert await code(token, part=1) == "confirmation_mismatch"
    assert await code(token, folder="root") == "confirmation_mismatch"
    first = await tools_images.generate_image(confirmation_token=token, part=2)

    # Once the record expired the row verifies them: its folder, its part.
    confirm_store._redis().delete(confirm_store._key(token))
    assert await code(token, part=3) == "confirmation_mismatch"
    assert await code(token, folder="Launch") == "confirmation_mismatch"
    late = await tools_images.generate_image(confirmation_token=token, part=2)
    assert late["replayed"] is True and late["generation_id"] == first["generation_id"]
    confirm_store._redis().delete(confirm_store._key(quote["confirmation_token"]))
    assert await code(quote["confirmation_token"], folder="Other") == "confirmation_mismatch"
    assert await code(quote["confirmation_token"], part=2) == "confirmation_mismatch"
    late = await tools_images.generate_image(confirmation_token=quote["confirmation_token"], folder="Launch", part=1)
    assert late["replayed"] is True and late["generation_id"] == started["generation_id"]
    assert len(provider["enqueued"]) == 3


async def test_write_prompt_writes_from_the_draft_and_its_default_sends_as_is(db, writer, provider, store):
    """`write_prompt` (with `post_id`) has the worker write the image prompt from
    `prompt` and the draft's text; without it the prompt goes as sent; with no post it is refused."""
    user, connection = writer
    post = make_post(db, user, social_connection_id=connection.id)

    await _quote_and_start(prompt="a fitting image for this post", post_id=str(post.id), write_prompt=True)
    await _quote_and_start(prompt="a lime on a desk", post_id=str(post.id))

    (_first, written), (_second, plain) = provider["enqueued"]
    assert written == {"source": "mcp", "write_prompt": True, "auto_skills": True}
    assert plain == {"source": "mcp", "auto_skills": True}
    with pytest.raises(ToolError) as exc:
        await tools_images.generate_image(prompt="a fitting image", write_prompt=True)
    assert error(exc)["code"] == "invalid_argument"


async def test_the_start_s_wait_keeps_its_takes(db, writer, provider, monkeypatch):
    """The start reads the first take while it waits; ``variant_ids`` outlives those reads (seen live 12-07)."""
    monkeypatch.setattr(tools_images, "WAIT_S", 0.05)
    monkeypatch.setattr(tools_images, "POLL_S", 0.01)
    _quote, started = await _quote_and_start(prompt="a lime", variants=2)
    assert started["status"] == "pending" and len(started["variant_ids"]) == 2


async def test_the_built_in_director_named_as_the_skill_is_taken_as_no_skill(db, writer, provider):
    # `video-director` is the steps the caller follows, not a skill that shapes a picture.
    quote = await tools_images.generate_image(prompt="a cat on a desk", skill="video-director")
    assert quote["status"] == "quote"
