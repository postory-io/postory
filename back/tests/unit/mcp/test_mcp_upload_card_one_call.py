"""One ``attach_media_from_chat`` call, one card, for a draft with several accounts.

(real claude.ai chat): Claude made three
parallel calls for the X, Threads and Bluesky drafts; the host drew a box for
each call of a tool that has a card, and after the upload a "Postory: 1 image
added to 3 drafts." user message appeared in the chat. ``also_post_ids``
let one call name the three drafts. Made that post ONE
draft for all three accounts, so one call is one draft again: the file is
stored once, must suit every account (``accounts_refusing`` names any that
cannot take it), and the card names each account with one rule line per
platform. ``also_post_ids`` is accepted and ignored for a cached catalog.
Separate calls for several DISTINCT drafts still share one card (
``test_mcp_upload_card_multi.py``). The card tells the model silently
(``ui/update-model-context`` / ``setWidgetState``) — never a chat message.
"""

from __future__ import annotations

import io
import re

import pytest
from fastmcp.exceptions import ToolError

from app.mcp import upload_card_ops as ops
from app.mcp.errors import McpFailure
from app.mcp.ratelimit import RateClass
from app.mcp.widgets.build import TEMPLATES_DIR
from tests.factories import make_post, make_user, make_x_connection
from tests.factories.connections import make_bluesky_connection, make_threads_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import encoded, error, rows, store  # noqa: F401

ORDER = ("x", "threads", "bluesky")


async def _call(**kwargs) -> dict:
    from app.mcp.tools_media_chat import attach_media_from_chat

    return await attach_media_from_chat(**kwargs)


def _token(post_id, part: int = 1) -> str:
    from app.mcp.widgets.payloads_media_upload import _mint

    return _mint(str(post_id), part)["token"]


def _spent(user) -> int:
    from app.mcp import ratelimit

    return ratelimit.peek(user.id, RateClass.MEDIA)["day"]


@pytest.fixture()
def trio(db, fake_redis, store, monkeypatch):
    """One draft for X (primary), Threads and Bluesky, and a Threads-only one."""
    user = make_user(db)
    x = make_x_connection(db, user, platform_username="me_x")
    threads = make_threads_connection(db, user, platform_username="me_th")
    bluesky = make_bluesky_connection(db, user, platform_username="me.bsky.social")
    post = make_post(db, user, social_connection_id=x.id, per_connection_settings={
        str(threads.id): {"target": True}, str(bluesky.id): {"target": True}})
    solo = make_post(db, user, social_connection_id=threads.id)
    as_caller(monkeypatch, db, user)
    return {"user": user, "post": post, "solo": solo, "x": x, "threads": threads,
            "bluesky": bluesky}


def _files(n: int) -> list[dict]:
    return [{"download_url": f"https://files.oaiusercontent.com/f{i}?sig=S", "file_id": f"f{i}"}
            for i in range(n)]


def _fetch_distinct(monkeypatch, fmt="PNG", mime="image/png", ext="png"):
    """Each chat file its own bytes (the same bytes twice are a duplicate)."""
    from app.mcp.media_bodies import Fetched

    def fetch(url, **kw):
        n = int(url.rsplit("/f", 1)[1].split("?")[0])
        data = encoded(fmt, size=(8 + n, 8))
        if kw.get("admit"):
            kw["admit"]("image", mime, len(data))
        return Fetched(data=data, mime=mime, ext=ext, width=8 + n, height=8)

    monkeypatch.setattr("app.mcp.media_fetch.fetch_media", fetch)


# --------------------------------------------------------------------------- #
# One draft, every account
# --------------------------------------------------------------------------- #
@pytest.mark.db
async def test_one_call_for_a_three_account_draft_shows_one_card_naming_each(db, trio):
    body = await _call(post_id=str(trio["post"].id))

    assert body["status"] == "awaiting_upload" and body["upload_card"] is True
    assert [a["platform"] for a in body["accounts"]] == list(ORDER)
    assert [a["label"] for a in body["accounts"]] == [
        "@me_x · X", "@me_th · Threads", "@me.bsky.social · Bluesky"]
    assert "every account" in body["message"] and "send anything" in body["message"]
    assert all(f"{n}:" in body["rules"] for n in ("X", "Threads", "Bluesky"))
    assert _spent(trio["user"]) == 0  # a card costs nothing

    access = ops.authorize(_token(trio["post"].id), RateClass.MEDIA)
    assert access.targets == ((trio["post"].id, 1),)
    state = ops.state(access)
    assert [a["label"] for a in state["accounts"]] == ["X", "Threads", "Bluesky"]
    assert [line.split(":")[0] for line in state["rule_lines"][:-1]] == ["X", "Threads", "Bluesky"]
    assert state["remaining"] == 4  # Bluesky's four, not X's and Threads' twenty

    landed = ops.upload(access, io.BytesIO(encoded("PNG")), "shot.png")
    assert landed["media"]["type"] == "image"
    assert len(rows(db, trio["post"])) == 1  # stored once, on the one Post
    assert _spent(trio["user"]) == 1


@pytest.mark.db
async def test_a_file_one_account_refuses_is_refused_with_each_reason(db, trio):
    """A GIF from the card: X and Bluesky take it, Threads (JPEG/PNG) does not."""
    await _call(post_id=str(trio["post"].id))
    access = ops.authorize(_token(trio["post"].id), RateClass.MEDIA)

    with pytest.raises(McpFailure) as raised:
        ops.upload(access, io.BytesIO(encoded("GIF", size=(9, 9))), "anim.gif")

    body = raised.value.to_dict()
    assert body["code"] == "validation_failed"
    assert body["accounts_refusing"] == [{
        "label": "@me_th · Threads", "platform": "threads",
        "code": "unsupported_image_type",
        "message": "Threads accepts JPEG and PNG images only"}]
    assert "update_draft connection_ids" in body["hint"] and "separate draft" in body["hint"]
    assert body["message"].startswith("Not every account of this draft can take this file.")
    assert rows(db, trio["post"]) == []
    assert _spent(trio["user"]) == 0


@pytest.mark.db
async def test_five_chat_images_on_a_three_account_draft(db, trio, monkeypatch):
    """Bluesky takes four images per part, X and Threads twenty: the fifth is
    refused for Bluesky by name; the four before it stay."""
    _fetch_distinct(monkeypatch)

    body = await _call(post_id=str(trio["post"].id), files=_files(5))

    assert body["status"] == "partial" and len(body["attached"]) == 4
    [fifth] = body["failed"]
    assert fifth["index"] == 4 and fifth["code"] == "validation_failed"
    assert [(a["platform"], a["code"]) for a in fifth["accounts_refusing"]] == [
        ("bluesky", "unsupported_media_set")]
    assert "update_draft connection_ids" in fifth["hint"]
    assert len(rows(db, trio["post"])) == 4
    assert _spent(trio["user"]) == 1  # one unit per call with files, as before


@pytest.mark.db
async def test_a_one_account_draft_is_refused_as_before(db, trio, monkeypatch):
    _fetch_distinct(monkeypatch, "GIF", "image/gif", "gif")

    body = await _call(post_id=str(trio["solo"].id), files=_files(1))

    assert "accounts" not in body
    [failed] = body["failed"]
    assert failed["code"] == "validation_failed" and "accounts_refusing" not in failed
    # Threads takes JPEG and PNG: the file itself is refused, so a new file is the fix.
    assert failed["hint"].startswith("This file was not attached") and "remove_media" not in failed["hint"]
    access_body = await _call(post_id=str(trio["solo"].id))
    assert "accounts" not in access_body and access_body["rules"].startswith("Threads:")


@pytest.mark.db
async def test_the_url_tool_is_refused_per_account_too(db, trio, monkeypatch):
    from app.mcp.tools_media import attach_media_from_url

    _fetch_distinct(monkeypatch, "GIF", "image/gif", "gif")
    with pytest.raises(ToolError) as raised:
        await attach_media_from_url(post_id=str(trio["post"].id),
                                    url="https://files.oaiusercontent.com/f0?sig=S")
    assert [a["platform"] for a in error(raised)["accounts_refusing"]] == ["threads"]


# --------------------------------------------------------------------------- #
# The retired also_post_ids
# --------------------------------------------------------------------------- #
@pytest.mark.db
async def test_also_post_ids_from_a_cached_catalog_is_accepted_and_ignored(db, trio):
    body = await _call(post_id=str(trio["post"].id), also_post_ids=[str(trio["solo"].id)])

    assert body["upload_card"] is True and "drafts" not in body
    access = ops.authorize(_token(trio["post"].id), RateClass.READ)
    assert access.targets == ((trio["post"].id, 1),)


async def test_also_post_ids_is_not_advertised():
    from app.mcp.server import mcp

    tool = await mcp.get_tool("attach_media_from_chat")
    props = tool.to_mcp_tool().model_dump(mode="json", exclude_none=True, by_alias=True)["inputSchema"]["properties"]
    assert set(props) == {"post_id", "part", "files", "folder"}


@pytest.mark.db
async def test_separate_calls_for_distinct_drafts_still_share_one_card(db, trio):
    first = await _call(post_id=str(trio["post"].id))
    other = await _call(post_id=str(trio["solo"].id))

    assert first["upload_card"] is True
    assert other["upload_card"] is False and other["upload_card_in_other_call"] is True
    assert "also_post_ids" not in other["message"]
    access = ops.authorize(_token(trio["post"].id), RateClass.READ)
    assert [t[0] for t in access.targets] == [trio["post"].id, trio["solo"].id]


# --------------------------------------------------------------------------- #
# The card's payload
# --------------------------------------------------------------------------- #
def _payload(body: dict) -> dict:
    from app.mcp.widgets import payloads_media_upload as pmu

    return pmu.media_upload_payload("attach_media_from_chat", body, {})


def test_the_payload_names_each_account_and_only_their_rules(monkeypatch):
    from app.mcp.widgets import payloads_media_upload as pmu

    monkeypatch.setattr(pmu, "_mint", lambda post_id, part: {"url": "https://x.test/api/mcp/uploads",
                                                             "token": "t", "expires_in": 3600})
    body = {"status": "awaiting_upload", "post_id": "p1", "part": 1, "platform": "x",
            "handle": "me", "upload_card": True, "rules": "r", "accounts": [
                {"platform": "x", "handle": "me", "label": "@me · X"},
                {"platform": "threads", "handle": "me", "label": "@me · Threads"},
            ]}
    payload = _payload(body)

    assert payload["state"] == "waiting"
    assert payload["targets"] == [{"platform": "x", "label": "X", "handle": "me", "part": 1,
                                   "accounts": [{"platform": "x", "label": "X", "handle": "me"},
                                                {"platform": "threads", "label": "Threads",
                                                 "handle": "me"}]}]
    assert [line.split(":")[0] for line in payload["rule_lines"][:-1]] == ["X", "Threads"]
    assert payload["rule_lines"][-1].startswith("Images:")
    assert "off_card" not in payload


def test_a_one_draft_payload_names_its_draft(monkeypatch):
    from app.mcp.widgets import payloads_media_upload as pmu

    monkeypatch.setattr(pmu, "_mint", lambda post_id, part: None)
    payload = _payload({"status": "awaiting_upload", "post_id": "p1", "part": 2,
                        "platform": "bluesky", "handle": "me.bsky.social", "upload_card": True})

    assert payload["state"] == "unavailable"
    assert payload["targets"] == [{"platform": "bluesky", "label": "Bluesky",
                                   "handle": "me.bsky.social", "part": 2}]
    assert len(payload["rule_lines"]) == 2 and payload["rule_lines"][0].startswith("Bluesky:")


# --------------------------------------------------------------------------- #
# The card says nothing in the chat
# --------------------------------------------------------------------------- #
CARD = (TEMPLATES_DIR / "media_upload.html").read_text(encoding="utf-8")
BRIDGE = (TEMPLATES_DIR / "_bridge.js").read_text(encoding="utf-8")


def test_no_card_writes_into_the_chat():
    """A card's line gets no Postory tool in ChatGPT and is the app's words in Claude (live 12-12), so a button does its
    thing itself (``B.act``) or the card says what to ask."""
    for path in (*TEMPLATES_DIR.glob("*.html"), *TEMPLATES_DIR.glob("*.js")):
        source = path.read_text(encoding="utf-8")
        assert "oa.sendFollowUpMessage" not in source and '"ui/message"' not in source and "B.say(" not in source, path.name


def test_the_model_is_told_silently_and_only_when_the_host_says_it_can():
    tell = re.search(r"function tellModel\(text\) \{(.*?)\n  \}\n", BRIDGE, re.S).group(1)
    assert '"ui/update-model-context"' in tell
    assert "isObj(hostCaps.updateModelContext)" in tell
    assert tell.index("updateModelContext") < tell.index("setWidgetState")
    assert "hostCaps = isObj(res) && isObj(res.hostCapabilities)" in BRIDGE
    # The line is ours: counts and platform names, never a file name.
    report = re.search(r"function report\(\) \{(.*?)\n  \}\n", CARD, re.S).group(1)
    assert "B.tellModel(" in report and "file_name" not in report


def test_a_remove_clears_the_last_result_line():
    """"Added to Bluesky. …" stayed after Remove emptied the
    drafts. A successful Remove clears it; a failed one changes nothing."""
    remove = re.search(r"function removeItem\(item, btn\) \{(.*?)\n  \}\n", CARD, re.S).group(1)
    ok, failed = remove.split("btn.disabled = false;", 1)
    assert 'K.notice($("result"), "", null, false);' in ok
    assert '$("result")' not in failed


def test_the_card_names_each_account_of_a_draft():
    who = re.search(r"function who\(t\) \{(.*?)\n  \}\n", CARD, re.S).group(1)
    assert "t.accounts" in who and 'join(" · ")' in who
    assert "off_card" not in CARD


def test_the_card_copy_is_plain():
    assert "Images for this draft go in the other Postory upload card" not in CARD
    assert "Nothing to do here: add the file in the Postory upload card in this reply" in CARD
    assert "This app cannot pass the chat's files to Postory" in CARD
    assert '"Add a file to your " + n + " drafts"' in CARD
    assert '"Part " + payload.part + " · "' in CARD and "payload.part > 1" in CARD
    assert "No need to send anything in the chat." in CARD
