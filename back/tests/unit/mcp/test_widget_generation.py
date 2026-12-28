"""The generation card ("…"):
an AI image or video from its price to the finished file. What would break silently:

* the payload is an allowlist: the confirmation token only as a live price's ``start``, never a URL outside the card's CSP;
* a pending take carries what the card needs to read it by itself (its id, its tool, its start, its usual time);
* every making tool answers with it, the two reads are the only tools it may call;
* a start answers at once, with the card's note, only in an app that draws cards.
"""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastmcp import Client, FastMCP

from app.config import settings
from app.mcp import links, live_start
from app.mcp.result_middleware import StructuredContentStrip
from app.mcp.widgets import DISPLAY_ONLY_TOOLS, PAYLOAD_KEY, TOOL_WIDGET, WIDGET_READ_TOOLS, WIDGETS, tool_registration
from app.mcp.widgets import payloads as P
from app.mcp.widgets import payloads_generation as G
from app.mcp.widgets.dev import cards_generation
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._media_support import encoded, store  # noqa: F401  (fixture imports)

MEDIA = "https://media.postory.test"
POST = "0b000000-0000-4000-8000-0000000000e1"
TAKE = "0e000000-0000-4000-8000-000000000001"
ASSET = "0a200000-0000-4000-8000-000000000001"


@pytest.fixture()
def media_origin(monkeypatch):
    monkeypatch.setattr(settings, "r2_public_url", MEDIA + "/bucket")
    monkeypatch.setattr(settings, "mcp_card_media_origins", "")


def _keys(payload: dict) -> None:
    assert set(payload) <= set(G.GENERATION_KEYS), set(payload) - set(G.GENERATION_KEYS)
    for item in payload.get("items") or ():
        assert set(item) <= set(G.ITEM_KEYS), set(item) - set(G.ITEM_KEYS)


def _video(status: str, **extra) -> dict:
    body = {"generation_id": TAKE, "status": status, "model": "bytedance/seedance-2.6-flash", "aspect_ratio": "9:16",
            "duration": 12, "resolution": "720p", "sound": True, "price_credits": 96.0, "credits_charged": 0.0,
            "destination": {"type": "library", "url": "https://evil.example"}}
    return {**body, **extra}


def test_every_making_tool_hosts_the_card_and_only_the_reads_are_callable():
    spec = WIDGETS["generation"]
    assert {*spec.tools, *spec.feeds} == {*G.IMAGE_TOOLS, *G.VIDEO_TOOLS}
    assert all(TOOL_WIDGET[t] is spec for t in spec.tools) and set(spec.tools) <= DISPLAY_ONLY_TOOLS
    assert set(spec.feeds) == {"get_image_generation", "get_video_generation"} <= set(WIDGET_READ_TOOLS)
    # One file, one card: a read fills the open card (the app may call it) and draws none of its own.
    for tool in spec.feeds:
        app, meta = tool_registration(tool)
        assert tool not in TOOL_WIDGET and app == {"visibility": ["model", "app"]}
        assert meta == {"openai/widgetAccessible": True}


def test_a_quote_shows_the_price_and_no_start_without_its_stored_confirmation():
    body = {"status": "quote", "price_credits": 96, "balance_credits": 412.5, "aspect_ratio": "9:16", "duration": 12,
            "model": {"id": "bytedance/seedance-2.6-flash", "label": "Seedance 2.6 Flash"}, "resolution": "720p",
            "left_out_notes": ["One photo was left out."], "confirmation_token": "SECRET-TOKEN",
            "destination": {"type": "library", "url": "https://evil.example"}}
    card = G.generation_payload("generate_video", body, {"prompt": " @mira waves "})
    _keys(card)
    assert card["mode"] == "quote" and card["kind"] == "video" and card["model"] == "Seedance 2.6 Flash"
    assert card["price_credits"] == 96 and card["prompt"] == "@mira waves" and card["expected_seconds"] > 30
    assert card["notes"] == ["One photo was left out."]
    assert card["destination"] == {"type": "library", "link": links.media_library_url()}
    assert "SECRET-TOKEN" not in json.dumps(card) and "evil.example" not in json.dumps(card)


def test_a_quote_that_follows_a_video_says_what_the_video_adds():
    body = {"status": "quote", "price_credits": 390, "reference_videos_credits": 195, "duration": 13,
            "model": {"id": "alibaba/happywan", "label": "HappyWan"}, "reference_videos": [{"kind": "library", "id": "x", "seconds": 13}]}
    [note] = G.generation_payload("generate_video", body, {"prompt": "copy it"})["notes"]
    assert "adds 195" in note and "up to 195" in note
    [carried_on] = G.generation_payload("generate_video", {**body, "continue_video": "y"}, {"prompt": "next"})["notes"]
    assert "up to" not in carried_on


def test_a_long_upscale_says_it_is_split_before_the_yes_and_why_a_model_is_missing():
    """A 32 s clip's Make it 1080p answered "too long" and did nothing (Claude, live 12-14): the price now says the
    video is split, made in parts and joined back; a model past its longest is named with its limit."""
    body = cards_generation._long_upscale_quote()
    card = G.generation_payload("upscale_video", body, {})
    assert card["notes"] == [body["split_note"]] and "2 parts" in card["notes"][0]
    body["upscalers"][1].update(refusal="upscale_too_long", parts=1)
    card = G.generation_payload("upscale_video", body, {})
    assert card["notes"][1:] == ["Flux Upscale takes videos up to 120 s."] and "options" not in card


def test_a_made_clip_carries_the_longest_video_an_upscaler_takes():
    from app.services.videos.models import UPSCALERS

    card = G.generation_payload("get_video_generation", cards_generation._video("succeeded"), {})
    assert card["upscale_max_seconds"] == max(u.max_seconds for u in UPSCALERS.values())


def test_an_upscale_quote_names_each_model_that_can_take_the_video():
    card = G.generation_payload("upscale_video", cards_generation._upscale_quote(), {"video_id": TAKE})
    assert card["action"] == "upscale" and card["duration_seconds"] == 12.1
    assert [(o["label"], o.get("chosen")) for o in card["options"]] == [("ByteDance Standard", True), ("Flux Upscale", None)]


def test_a_take_being_made_tells_the_card_what_to_read(media_origin):
    card = G.generation_payload("generate_video", _video("pending"), {"confirmation_token": "SECRET"})
    _keys(card)
    assert card["mode"] == "run" and card["read"] == "get_video_generation"
    assert card["items"] == [{"id": TAKE, "status": "pending"}]
    assert "SECRET" not in json.dumps(card)
    joined = G.generation_payload("edit_video", _video("pending", model="postory/edit"), {})
    assert joined["action"] == "edit" and "model" not in joined


def test_a_made_clip_is_played_from_a_csp_origin_only(media_origin):
    made = {"url": f"{MEDIA}/bucket/v.mp4", "width": 496, "height": 864, "duration_seconds": 12.08, "asset_id": ASSET}
    card = G.generation_payload("get_video_generation", _video("succeeded", video=made, credits_charged=91.0), {})
    _keys(card)
    [take] = card["items"]
    assert take["status"] == "done" and take["credits_charged"] == 91.0
    assert take["media"]["src"] == made["url"] and take["media"]["asset_id"] == ASSET
    blocked = G.generation_payload(
        "get_video_generation", _video("succeeded", video={**made, "url": "https://evil.example/v.mp4"}), {})
    assert blocked["items"][0]["media"]["preview"] == "blocked" and "evil.example" not in json.dumps(blocked)


def test_a_failed_take_says_why_in_plain_words():
    def why(tool, **extra):
        return G.generation_payload(tool, _video("failed", **extra), {})["items"][0]["reason"]

    assert why("get_video_generation", error_code="real_person_refused") == \
        G.VIDEO_FAILED_REASONS["real_person_refused"]
    assert why("get_video_generation", error_code="output_flagged") == G.VIDEO_FAILED_REASONS["output_flagged"]
    assert why("get_video_generation", error_code="new_code") == G.VIDEO_FAILED_OTHER
    assert why("get_image_generation", error_code="refused_by_provider") == \
        G.IMAGE_FAILED_REASONS["refused_by_provider"]


def test_the_card_carries_the_whole_script():
    from app.services.videos.models import longest_prompt

    assert G.PROMPT_CAP >= longest_prompt()


def test_the_harness_draws_every_state_through_the_real_builder():
    from app.mcp.widgets.dev.harness import call_result, error_result, page

    states, calls = cards_generation.states(call_result, error_result)
    assert set(calls) >= {f"get_video_generation|{cards_generation.LIVE}"}
    for name, state in states.items():
        card = ((state["result"] or {}).get("_meta") or {}).get(PAYLOAD_KEY)
        if card is not None:
            _keys(card)
            rest = {k: v for k, v in card.items() if k != "start"}
            assert "fixture-token" not in json.dumps(rest) and ("start" not in card or card["mode"] == "quote"), name
    assert "Postory AI image or video" in page("generation")


@pytest.mark.parametrize("draws, waited", [(True, 0), (False, 1), (None, 1)])
async def test_a_start_answers_at_once_only_where_the_card_shows_the_rest(monkeypatch, draws, waited):
    from app.mcp import tools_videos

    calls = []

    async def cards():
        return draws

    async def wait(_caller, body, seconds):
        calls.append(seconds)
        return body

    monkeypatch.setattr(live_start.card_host, "tool_client_renders_cards", cards)
    monkeypatch.setattr(tools_videos, "_wait", wait)
    body = await tools_videos._started(None, _video("pending"))
    assert len(calls) == waited
    assert ("card_note" in body) == (waited == 0)
    if not waited:
        assert "end your turn" in body["card_note"] and "get_video_generation" in body["card_note"]
        assert "card_note" not in await tools_videos._started(None, _video("succeeded"))


@pytest.mark.parametrize("draws", [True, False])
async def test_a_pending_read_ends_the_turn_where_the_card_is_drawn(monkeypatch, draws):
    """Claude read one 8-minute video 41 times: the pending answer only said ``next: get_video_generation``."""
    from app.mcp import tools_videos
    from app.mcp.registry import TOOL_MANIFEST

    async def cards():
        return draws

    async def as_is(_caller, body, _seconds):
        return body

    state = {"status": "pending"}
    monkeypatch.setattr(live_start.card_host, "tool_client_renders_cards", cards)
    monkeypatch.setattr(tools_videos, "resolve_caller", lambda: None)
    monkeypatch.setattr(tools_videos, "_wait", as_is)
    monkeypatch.setattr(
        tools_videos.video_ops, "read",
        lambda *_: {**_video(state["status"]), **({"next": "get_video_generation"} if state["status"] == "pending" else {})},
    )
    read = TOOL_MANIFEST["get_video_generation"].body
    body = await read("5f0c1b1e-0000-4000-8000-000000000001")
    assert ("card_note" in body) == draws and ("next" in body) == (not draws)
    if draws:
        assert "not call `get_video_generation` again in this turn" in body["card_note"]
    state["status"] = "succeeded"
    assert "card_note" not in await read("5f0c1b1e-0000-4000-8000-000000000001")


def _server() -> FastMCP:
    from app.mcp.server import register_tools

    server = FastMCP("widget-generation-test", middleware=[StructuredContentStrip()])
    register_tools(server)
    return server


@pytest.mark.db
async def test_an_image_over_the_wire_from_price_to_picture(db, fake_redis, store, monkeypatch, media_origin):
    from decimal import Decimal

    from app.mcp import tools_images
    from app.models.image_generation import ImageGeneration
    from app.models.post_media import PostMedia
    from app.services.images import generate, jobs
    from tests.factories import make_credit_purchase, make_post, make_user, make_x_connection
    from tests.unit.mcp._caller import as_caller

    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    make_x_connection(db, user, platform_user_id="1", platform_username="me")
    as_caller(monkeypatch, db, user)
    db.commit()
    monkeypatch.setattr(generate, "call_provider", lambda prompt, model, aspect, **kw: generate.ProviderImage(
        data=encoded("PNG", (64, 48)), cost_usd=Decimal("0.0391")))
    monkeypatch.setattr("app.tasks.images.generate_image.delay", lambda gid, **kw: None)
    monkeypatch.setattr(tools_images, "WAIT_S", 0)
    # The card's rows are read on a worker thread; in a test every session is the test's own.
    monkeypatch.setattr(G, "_session", lambda: _Kept(db))

    async with Client(_server()) as client:
        quote = await client.call_tool("generate_image", {"prompt": "a lime"})
        token = json.loads(quote.content[0].text)["confirmation_token"]
        card = quote.meta[PAYLOAD_KEY]
        assert card["mode"] == "quote" and card["prompt"] == "a lime"
        # What the card's button calls: this price alone, till it closes, and the key its start will carry.
        press = card["start"]
        assert set(press) == set(G.START_KEYS) and press["tool"] == "generate_image" and press["token"] == token
        assert token not in json.dumps({**card, "start": None})
        unmade = await client.call_tool(press["read"], {"generation_id": press["key"]}, raise_on_error=False)
        assert unmade.is_error and json.loads(unmade.content[0].text)["code"] == "not_found"

        started = await client.call_tool(press["tool"], {"confirmation_token": press["token"]})
        body = json.loads(started.content[0].text)
        card = started.meta[PAYLOAD_KEY]
        assert body["status"] == "pending" and card["items"][0]["id"] == body["generation_id"]
        assert card["read"] == "get_image_generation" and card["prompt"] == "a lime" and card["started_at"]
        assert token not in json.dumps(card)

        jobs.run_generation(db, body["generation_id"])
        done = await client.call_tool("get_image_generation", {"generation_id": body["generation_id"], "wait_s": 0})
        [take] = done.meta[PAYLOAD_KEY]["items"]
        assert take["status"] == "done" and take["media"]["src"].startswith(MEDIA) and take["media"]["asset_id"]

        # A second press, and the same chat opened a day later: the same image, nothing started again.
        again = await client.call_tool("generate_image", {"confirmation_token": token})
        assert json.loads(again.content[0].text)["generation_id"] == body["generation_id"]
        fake_redis.flushall()
        later = await client.call_tool(press["read"], {"generation_id": press["key"], "wait_s": 0})
        assert later.meta[PAYLOAD_KEY]["items"] == [take]
        assert db.query(ImageGeneration).filter_by(user_id=user.id).count() == 1

        # Put on a draft, the card drawn again says so; offered "Use in a post" anew it made a second draft (ChatGPT).
        # An archived post frees the file again.
        post = make_post(db, user)
        db.add(PostMedia(post_id=post.id, user_id=user.id, r2_key="k", public_url=MEDIA + "/k.png", media_type="image",
                         mime_type="image/png", file_size=1, file_name="k.png", status="uploaded",
                         asset_id=UUID(take["media"]["asset_id"])))
        db.commit()

        async def on_post():
            read = await client.call_tool("get_image_generation", {"generation_id": body["generation_id"], "wait_s": 0})
            return read.meta[PAYLOAD_KEY].get("on_post")

        assert await on_post() == {"status": "draft", "link": links.draft_url(post.id)}
        post.status = "archived"
        db.commit()
        assert await on_post() is None


def test_a_chat_opened_again_shows_what_the_cards_button_made():
    """A user's ChatGPT chat reopened on the prices, each asking for a press to see what it had made."""
    def page(name):
        return (Path(G.__file__).parent / "templates" / name).read_text()

    card, voice, bridge = page("generation.html"), page("voice.html"), page("_bridge.js")
    assert "B.keep(card || start.key" in card and "if (mine && !mine.many) { onResult(made); return; }" in card
    # A price past its time that nothing started is read once: "no such generation" is kept, never asked again.
    assert 'B.kept("none-" + start.key)' in card and 'err.code === "not_found"' in card and 'B.keep("none-" + start.key' in card
    assert "B.keep(mark(start)" in voice and "B.again(start.tool, start.token, mark(start))" in voice
    # With no press, only a token this browser saw spent is asked again: it answers what it made, it starts nothing.
    again = bridge.split("function again(", 1)[1].split("return hostCall", 1)[0]
    assert "!kept(card)" in again and "Promise.reject" in again


def test_a_take_made_leaves_the_other_takes_playing():
    """The card was drawn again for each take: the one being watched went back to its start, its full screen closed."""
    card = (Path(G.__file__).parent / "templates" / "generation.html").read_text()
    read = card.split("function read()", 1)[1].split("function onResult", 1)[0]
    assert "if (drawn) landed(left.filter(" in read and "else draw();" in read
    landed = card.split("function landed(", 1)[1].split("function action(", 1)[0]
    assert "B.clear" not in landed and "draw()" not in landed
    # Only the made take's clock goes; the header, the sum and the closing hint follow.
    assert "t !== old.tick" in landed and "K.header(" in landed and "factsOfAll(p)" in landed and "chooseHint(p)" in landed


class _Kept:
    """The test's session, never closed by the code under test."""

    def __init__(self, db):
        self._db = db

    def __getattr__(self, name):
        return (lambda: None) if name == "close" else getattr(self._db, name)


@pytest.mark.db
def test_a_clip_being_made_names_its_files_and_an_edit_never_says_it_lost_its_sound(db, store, monkeypatch, media_origin):
    """What a chat in Claude showed: the quote named the hero and the bottle, the clip being made called
    both "Reference", an upscale called the user's own video that too, and an edit with speech in it read "no sound"."""
    from app.mcp.video_ops import read_row
    from app.models.element import Element
    from app.models.video_generation import VideoGeneration
    from app.services.videos import models
    from tests.factories import make_user
    from tests.unit.mcp._media_support import make_asset

    user = make_user(db)
    hero, other, clip = (make_asset(db, user, store, name=n, media_type=t)
                         for n, t in (("a.png", "image"), ("b.png", "image"), ("c.mp4", "video")))
    db.add(Element(user_id=user.id, name="Maya", slug="maya", category="character", asset_ids=[str(hero.id)]))
    ref = lambda asset: {"kind": "asset", "id": str(asset.id)}  # noqa: E731

    def row(model, **kw):
        made = VideoGeneration(user_id=user.id, status="queued", model=model, prompt="p", aspect="9:16", duration_s=5,
                               resolution="720p", target="library", price_credits=1, idempotency_key=uuid4(), **kw)
        db.add(made)
        db.flush()
        return made

    monkeypatch.setattr(G, "_session", lambda: _Kept(db))

    def labels(made):
        card = G.generation_payload("get_video_generation", read_row(db, made), None, user.id)
        _keys(card)
        return [s["label"] for s in card["sources"]], card

    made, _ = labels(row("bytedance/seedance-2.6-flash", sound=True, reference_photos=[ref(hero), ref(other)]))
    assert made == ["Maya", "Reference"]
    cut = row(models.EDIT_MODEL, sound=False, reference_videos=[ref(clip)])
    made, card = labels(cut)
    assert made == ["Your video"] and "sound" not in card and read_row(db, cut)["sound"] is None


def test_two_presses_at_once_answer_one_making(fake_redis):
    """A double click, or a press beside the user's yes in the chat: the second waits for the first one's row and
    answers it, never "this price expired". Another token waits for nobody."""
    import threading
    import time

    from app.mcp import change_ops, confirm_store, image_ops, upscale_ops, video_ops

    for ops in (image_ops, video_ops, upscale_ops, change_ops):
        assert hasattr(ops.start, "__wrapped__"), ops.__name__

    rows, inside, most = {}, [], []

    @confirm_store.one_spend_at_a_time
    def start(_caller, token):
        if token in rows:
            return f"{rows[token]} replayed"
        inside.append(token)
        most.append(inside.count(token))
        time.sleep(0.3)
        rows[token] = f"made {token}"
        inside.remove(token)
        return rows[token]

    answers = []
    calls = [threading.Thread(target=lambda t=t: answers.append(start(None, t))) for t in ("a", "a", "a", "b")]
    for c in calls:
        c.start()
    for c in calls:
        c.join()
    assert sorted(answers) == ["made a", "made a replayed", "made a replayed", "made b"] and max(most) == 1
    assert not list(fake_redis.scan_iter("*:turn"))


def test_a_refused_start_gives_its_turn_back(fake_redis):
    from app.mcp import confirm_store

    @confirm_store.one_spend_at_a_time
    def start(_caller, _token):
        raise ValueError("refused")

    for _ in range(2):
        with pytest.raises(ValueError):
            start(None, "a")
    assert not list(fake_redis.scan_iter("*:turn"))


async def test_a_repeated_start_still_says_so_after_the_wait(monkeypatch):
    """The wait's own reads know nothing of the start: its ``replayed`` and takes outlive them."""
    from app.mcp import tools_images

    made = {"status": "succeeded", "generation_id": str(uuid4())}
    monkeypatch.setattr(tools_images, "POLL_S", 0)
    monkeypatch.setattr(tools_images.image_ops, "read", lambda _caller, _id: made)
    body = await tools_images._wait(None, {**made, "status": "pending", "replayed": True, "variant_ids": ["a", "b"]}, 5)
    assert body == {**made, "replayed": True, "variant_ids": ["a", "b"]}
    assert "replayed" not in await tools_images._wait(None, {**made, "status": "pending"}, 5)
