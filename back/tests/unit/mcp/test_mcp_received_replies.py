"""MCP ``list_received_replies`` and ``get_replies_to_answer``.

* unanswered means NEITHER a walk-seen answer NOR an archived reply of the
  user's to the row; probable spam and tombstoned rows stay out by default;
* an agent item is trimmed (no avatar, media URLs preserved, parent text capped) unless it
  asks for the full thread;
* the keyset cursor pages without gaps and is bound to the filters it was cut for;
* ``get_replies_to_answer`` returns the replies to answer AND, per reply, the
  user's latest own non-self-thread replies, never including that reply's own
  answer nor the tweet a nested reply answers (was a vector
  match over embedded replies);
* both listings carry ``total`` (same filters, same number on every page) and
  ``get_replies_to_answer`` the ``format`` the agent lays its drafts out in;
* its three selectors: ``reply_ids``, ``post_id`` (an id or a status URL, with
  the ``post`` block that says whether X may have more), or neither.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from fastmcp.exceptions import ToolError

from app.mcp.tools_received import get_replies_to_answer, list_received_replies
from app.models.x_import import XImportedReply
from app.models.x_received_reply import XReceivedReply, XReplyAnchor
from tests.factories import make_post, make_scheduled_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db

_NOW = datetime.now(timezone.utc)


@pytest.fixture()
def account(db, monkeypatch):
    user = make_user(db)
    conn = make_x_connection(db, user, platform_user_id="1", platform_username="owner")
    as_caller(monkeypatch, db, user)
    return user, conn


def _received(db, conn, pid: str, *, hours: float, **kw) -> XReceivedReply:
    row = XReceivedReply(
        user_id=conn.user_id, social_connection_id=conn.id, platform_post_id=pid,
        conversation_id="100", parent_post_id=kw.pop("parent", "100"),
        parent_kind=kw.pop("parent_kind", "post"), parent_text=kw.pop("parent_text", "my post"), root_is_mine=True,
        author_id="900", author_username="fan", author_display_name="Fan",
        author_avatar_url="https://img/fan.jpg", author_followers=12,
        text=kw.pop("text", f"reply {pid}"), posted_at=_NOW - timedelta(hours=hours),
        media_urls=["https://img/m.jpg"], context=kw.pop("context", [{"id": "100", "is_mine": True}]),
        **kw,
    )
    db.add(row)
    db.flush()
    return row


def _my_reply(db, conn, pid: str, *, parent: str, hours: float = 5, **kw):
    row = XImportedReply(
        user_id=conn.user_id, social_connection_id=conn.id, platform_post_id=pid,
        text=kw.pop("text", f"my answer {pid}"), posted_at=_NOW - timedelta(hours=hours),
        parent_post_id=parent, parent_text="their post", parent_author_username="someone",
        permalink=f"https://x.com/owner/status/{pid}", **kw,
    )
    db.add(row)
    db.flush()
    return row


@pytest.fixture()
def inbox(db, account):
    _user, conn = account
    _received(db, conn, "2001", hours=5, parent_text="x" * 400, text="Q&amp;A: 1 &lt; 2",
              context=[{"id": "100", "is_mine": True, "text": "tips &amp; tricks"}])  # unanswered
    _received(db, conn, "2002", hours=4, answered_reply_id="9001")             # walk saw the answer
    _received(db, conn, "2003", hours=3)                                       # answered since
    _my_reply(db, conn, "9003", parent="2003", hours=2, text="yes &amp; no", likes=4, views=120)
    _received(db, conn, "2004", hours=2, section="LowQuality")                 # probable spam
    _received(db, conn, "2005", hours=1, unavailable_at=_NOW)                  # tombstoned
    _received(db, conn, "2006", hours=6, parent="555", parent_text="my answer")  # under an answer
    return conn


async def test_the_default_listing_is_unanswered_ranked_and_trimmed(db, fake_redis, inbox):
    body = await list_received_replies()
    assert [i["id"] for i in body["items"]] == ["2001", "2006"]
    assert body["has_more"] is False

    item = body["items"][0]
    assert "timestamp" not in item and item["media_urls"] == ["https://img/m.jpg"]
    assert "avatar_url" not in item["author"]
    assert item["author"]["username"] == "fan" and item["author"]["followers"] == 12
    assert item["text"] == "Q&A: 1 < 2", "X's HTML entities are decoded on the way out"
    # Cut within PARENT_TEXT_CAP by `common.cap_text`, and flagged: one
    # 400-char word has no whitespace to cut at, so it is a hard cut + "…".
    assert item["in_reply_to"]["text"] == "x" * 279 + "…"
    assert item["in_reply_to"]["text_truncated"] is True
    # The reply sits directly under the user's own post, so the root IS
    # `in_reply_to` and the tool does not say it twice.
    assert "root" not in item
    assert "thread" not in item
    assert "answered" not in item and "my_answer" not in item
    assert "low_quality" not in item
    # A reply under the user's ANSWER is not at the root: there it is said.
    assert body["items"][1]["root"] == {"id": "100", "is_mine": True}
    # Never imported: the stream is flagged, with the way to fix it.
    assert body["freshness"]["stale"] is True
    assert "received_replies" in body["freshness"]

    full = (await list_received_replies(full_context=True))["items"][0]
    assert full["in_reply_to"]["text"] == "x" * 400
    assert "text_truncated" not in full["in_reply_to"]
    assert full["thread"] == [{"id": "100", "is_mine": True, "text": "tips & tricks"}]


async def test_a_reply_whose_answer_waits_in_the_queue_is_not_to_answer(db, fake_redis, account):
    """"the next 10" got the nine still being sent; their answers would be refused. A failed one is back."""
    user, conn = account
    for n, status in (("2001", "pending"), ("2002", "failed"), ("2003", None)):
        _received(db, conn, n, hours=int(n[-1]))
        if status:
            post = make_post(db, user, content="thanks", status="scheduled", social_connection_id=conn.id,
                             reply_to_platform_post_id=n)
            make_scheduled_post(db, user, post, conn, status=status, scheduled_at=_NOW + timedelta(minutes=5))
    body = await get_replies_to_answer(refresh=False)
    assert ([i["id"] for i in body["items"]], body["total"]) == (["2002", "2003"], 2)
    assert (await list_received_replies(unanswered_only=False))["total"] == 3


async def test_every_row_and_both_answer_sources_show_when_asked(db, fake_redis, inbox):
    body = await list_received_replies(unanswered_only=False, include_low_quality=True)
    assert body["total"] == 5 and body["unanswered_total"] == 3
    unanswered = await list_received_replies(include_low_quality=True)
    assert unanswered["total"] == body["unanswered_total"]
    assert "unanswered_total" not in unanswered
    empty = await list_received_replies(unanswered_only=False, post_id="99999")
    assert empty["total"] == empty["unanswered_total"] == 0
    items = {i["id"]: i for i in body["items"]}
    assert list(items) == ["2004", "2003", "2002", "2001", "2006"], "tombstoned stays out"
    assert items["2004"]["low_quality"] is True
    assert items["2003"]["my_answer"]["id"] == "9003"
    assert items["2003"]["my_answer"]["text"] == "yes & no"

    # The Data page's feed (`GET /data/content?stream=received_replies`) decodes alike.
    from app.services.x_data import received_read

    page = {i["id"]: i for i in received_read.list_content(db, inbox.id)["items"]}
    assert page["2001"]["text"] == "Q&A: 1 < 2"
    assert page["2003"]["my_answer"]["text"] == "yes & no"
    # The archived answer carries its own counts; the walk-seen one has none.
    assert page["2003"]["my_answer"]["metrics"] == {
        "likes": 4, "reposts": 0, "replies": 0, "quotes": 0, "views": 120,
    }
    assert items["2002"]["answered"] is True
    assert items["2002"]["my_answer"] == {
        "id": "9001", "text": None, "posted_at": None,
        "permalink": "https://x.com/i/web/status/9001",
    }

    under_answer = await list_received_replies(post_id="555")
    assert [i["id"] for i in under_answer["items"]] == ["2006"]


async def test_the_cursor_pages_without_gaps_and_is_bound_to_its_filters(db, fake_redis, inbox):
    seen, cursor = [], None
    while True:
        body = await list_received_replies(unanswered_only=False, limit=2, cursor=cursor)
        seen += [i["id"] for i in body["items"]]
        if not body["has_more"]:
            break
        cursor = body["next_cursor"]
    assert seen == ["2003", "2002", "2001", "2006"]

    first = await list_received_replies(unanswered_only=False, limit=1)
    with pytest.raises(ToolError, match="bad_cursor"):
        await list_received_replies(unanswered_only=True, limit=1, cursor=first["next_cursor"])


async def test_the_data_page_feed_filters_answered_by_the_same_rule(db, fake_redis, inbox):
    """`GET /data/content?stream=received_replies&answered=` — both answer sources
    count, the cursor walks the filtered set, coverage is narrowed alike, and the
    archive streams ignore the parameter."""
    from app.services.x_data import read

    def page(answered, **kw):
        return read.list_content(db, inbox.id, stream="received_replies", answered=answered, **kw)

    # The feed lists spam and tombstoned rows too (the MCP default hides them).
    assert [i["id"] for i in page(None)["items"]] == ["2005", "2004", "2003", "2002", "2001", "2006"]
    answered = page(True)
    assert [i["id"] for i in answered["items"]] == ["2003", "2002"]
    assert answered["coverage"]["total"] == 2
    unanswered = page(False, limit=2)
    assert [i["id"] for i in unanswered["items"]] == ["2005", "2004"] and unanswered["has_more"]
    last = unanswered["items"][-1]
    rest = page(False, before_posted_at=datetime.fromisoformat(last["posted_at"]), before_id=last["id"])
    assert [i["id"] for i in rest["items"]] == ["2001", "2006"]
    assert rest["coverage"]["total"] == 4
    assert read.list_content(db, inbox.id, stream="posts", answered=True)["items"] == []


async def test_the_newest_replies_come_back_with_the_latest_own_replies_as_examples(
    db, fake_redis, account
):
    _user, conn = account
    _received(db, conn, "3001", hours=1, text="How do you grow on X?")
    _my_reply(db, conn, "9101", parent="7001", hours=30, text="Post daily &amp; reply.")
    _my_reply(db, conn, "9102", parent="7002", hours=3, text="Newest &lt;3 answer.")
    # A self-thread part is the user talking to themselves: never an example.
    _my_reply(db, conn, "9103", parent="7003", hours=1, is_self_thread=True)

    body = await get_replies_to_answer(examples_per_reply=2)

    # One draft per reply by default, more only on the user's ask (
    # it was three since 2026-09-14).
    assert body["drafts_per_reply"] == 1
    assert "Draft one answer per reply" in body["note"]
    assert "more options only if the user asks" in body["note"]
    # The handoff the NOTE describes: the option the user picked is sent FROM
    # Postory, by the item's own id, through `answer_replies`' own two calls.
    # It named `create_draft with reply_to` until 2026-09-20 — a parameter that
    # no longer exists, in a note the agent reads on every call.
    assert "answer_replies with items of {reply_to, text}" in body["note"]
    # X prepends the answered handle itself; a draft that repeats it shows twice.
    assert "do not start it with @author" in body["note"]
    assert "confirmation_token" in body["note"]
    assert "preflight_publish" not in body["note"] and "create_draft" not in body["note"]
    # ...and the manual route survives as the fallback when that is refused.
    assert "reply_url" in body["note"]
    # Never imported, so the agent is told to offer the fetch first.
    assert body["freshness"]["stale"] is True
    (item,) = body["items"]
    # The listing's own item shape, plus the examples.
    assert item["id"] == "3001" and item["author"]["username"] == "fan"
    assert "avatar_url" not in item["author"] and item["media_view"]["tool"] == "get_post_media"
    assert item["reply_url"] == "https://x.com/intent/post?in_reply_to=3001"
    examples = item["examples"]
    # The latest own replies, newest first (was: a vector match, then a top-up).
    assert [e["reply_id"] for e in examples] == ["9102", "9101"]
    assert all("similarity" not in e for e in examples)
    # An example is read for its words: its link is x.com/i/web/status/<reply_id>
    # and nothing drafts from when it was posted (≈700 tokens a call).
    assert all("permalink" not in e and "posted_at" not in e for e in examples)
    # Both sources decode X's entities the same way.
    assert examples[0]["my_reply"] == "Newest <3 answer."
    assert examples[1]["my_reply"] == "Post daily & reply."


async def test_writer_instructions_carry_the_general_and_the_accounts_own_or_nothing(
    db, fake_redis, account
):
    # A reply draft follows the creator's writer instructions — the
    # general ones and the account's own after them (the own win on a conflict),
    # the same text get_voice_profile and in-app drafting resolve; "" with none.
    user, conn = account
    _received(db, conn, "3101", hours=1)

    body = await get_replies_to_answer()
    assert body["writer_instructions"] == ""
    assert "follow writer_instructions, when not empty, over both" in body["note"]

    user.agent_preferences = {"writer_preferences": {"enabled": True, "content": "Short sentences."}}
    conn.writer_instructions = "No hashtags."
    db.flush()

    text = (await get_replies_to_answer())["writer_instructions"]
    assert "Short sentences." in text and "No hashtags." in text
    assert text.index("Short sentences.") < text.index("No hashtags.")


async def test_zero_examples_means_zero_and_only_an_unset_value_means_five(
    db, fake_redis, account
):
    """``examples_per_reply=0`` is "the replies WITHOUT the voice examples".

    It was clamped as if it were unset and answered with five — the one number
    the caller had explicitly ruled out. Unset still means five, five is still
    the cap.
    """
    _user, conn = account
    _received(db, conn, "3301", hours=1, text="How do you grow on X?")
    for n in range(6):
        _my_reply(db, conn, f"95{n:02d}", parent=f"70{n:02d}", hours=n + 2)

    zero = await get_replies_to_answer(examples_per_reply=0)
    assert [item["examples"] for item in zero["items"]] == [[]]

    unset = await get_replies_to_answer()
    assert len(unset["items"][0]["examples"]) == 5, "the default is still five"

    over = await get_replies_to_answer(examples_per_reply=99)
    assert len(over["items"][0]["examples"]) == 5, "five is still the cap"


async def test_reply_ids_name_the_rows_and_an_items_own_answer_is_never_its_example(
    db, fake_redis, account
):
    _user, conn = account
    _received(db, conn, "3101", hours=1, text="How do you grow on X?",
              answered_reply_id="9201")
    # The user's OWN answer to 3101: the newest reply, and the one reply that
    # cannot be an example of how to answer 3101.
    _my_reply(db, conn, "9201", parent="3101", hours=1, text="Post daily.")
    _my_reply(db, conn, "9202", parent="7002", hours=5, text="Reply to everyone.")

    body = await get_replies_to_answer(reply_ids=["3101", "nope"], examples_per_reply=2)

    assert body["not_found"] == ["nope"]
    (item,) = body["items"]
    assert item["my_answer"]["id"] == "9201"
    ids = [e["reply_id"] for e in item["examples"]]
    assert ids == ["9202"], "the reply's own answer is excluded, not topped back up"


async def test_get_replies_to_answer_refuses_two_selectors_or_an_oversized_batch(
    db, fake_redis, account
):
    with pytest.raises(ToolError, match="invalid_argument"):
        await get_replies_to_answer(reply_ids=["2001"], post_id="100")
    with pytest.raises(ToolError, match="invalid_argument"):
        await get_replies_to_answer(reply_ids=[f"40{i:02d}" for i in range(11)])
    with pytest.raises(ToolError, match="invalid_argument"):
        await get_replies_to_answer(post_id="https://x.com/owner/photo")


async def test_total_is_the_filtered_count_on_every_page_and_absent_for_reply_ids(
    db, fake_redis, inbox
):
    """"43 unanswered, showing 5" needs the 43: ``has_more`` alone cannot say it."""
    # Unanswered, not spam, not tombstoned: 2001 and 2006 (the `inbox` fixture).
    first = await get_replies_to_answer(limit=1, examples_per_reply=0)
    assert first["total"] == 2 and first["has_more"] is True
    second = await get_replies_to_answer(
        limit=1, examples_per_reply=0, cursor=first["next_cursor"]
    )
    assert second["total"] == 2, "the cursor pages; it does not narrow the count"
    assert [i["id"] for i in first["items"] + second["items"]] == ["2001", "2006"]

    named = await get_replies_to_answer(reply_ids=["2001"], examples_per_reply=0)
    assert "total" not in named, "named rows have no listing to count"

    listed = await list_received_replies(limit=1)
    assert listed["total"] == 2
    everything = await list_received_replies(unanswered_only=False, include_low_quality=True)
    assert everything["total"] == 5, "the filters move it; tombstoned still stays out"


async def test_a_nested_replys_parent_is_never_one_of_its_examples(
    db, fake_redis, account
):
    """The user's reply being answered is already ``in_reply_to``: an example
    slot spent repeating it (seen on) teaches nothing."""
    _user, conn = account
    _received(db, conn, "3401", hours=1, parent="9401", parent_kind="reply",
              parent_text="my answer", text="Agreed, but how often?")
    _my_reply(db, conn, "9401", parent="7001", hours=2, text="my answer")
    _my_reply(db, conn, "9402", parent="7002", hours=5, text="Daily.")
    _my_reply(db, conn, "9403", parent="7003", hours=3, text="Weekly.")

    body = await get_replies_to_answer(examples_per_reply=2)

    (item,) = body["items"]
    assert item["in_reply_to"]["id"] == "9401" and item["in_reply_to"]["kind"] == "reply"
    # 9401 is the newest reply: without the exclusion it would take the first slot.
    assert [e["reply_id"] for e in item["examples"]] == ["9403", "9402"]


async def test_the_format_numbers_the_options_and_says_how_to_page(
    db, fake_redis, inbox
):
    body = await get_replies_to_answer(limit=1, examples_per_reply=0)
    layout = body["format"]
    # One draft per item by default; numbered options only when the user asks
    # for more (— three options per item since 2026-09-14).
    assert "one draft" in layout
    # An ask to answer is the yes to send; an ask for drafts is not.
    assert "Reply 2 to send it" not in layout
    assert "When they asked only for drafts" in layout
    note = body["note"]
    assert "that ask is the yes" in note and "send nothing until the user says so" in note
    assert "only when the user asks for more options" in layout
    assert "N.1, N.2, N.3" in layout
    assert "say next" in layout and "next_cursor" in layout
    assert "blockquote" in layout and "verbatim" in layout
    # A response body an agent quotes: a backtick there reads as a tool name.
    assert "`" not in layout


def test_a_reply_url_is_built_only_from_an_id_x_would_recognise():
    """An X status id is a snowflake — digits and nothing else.

    Every other id we hold is ours (``upe:<uuid>`` from the legacy copy, a
    fixture's name), and a composer addressed to one sends the user nowhere. So
    the key is omitted rather than wrong.
    """
    from app.mcp.reply_prep_ops import reply_url_for

    assert reply_url_for("1700000000000000001") == (
        "https://x.com/intent/post?in_reply_to=1700000000000000001"
    )
    assert reply_url_for("upe:0b6f") is None
    assert reply_url_for(None) is None
    assert reply_url_for("") is None


def test_the_answered_posts_text_is_cut_on_a_word_and_flagged():
    from app.mcp.received_ops import _cap
    from app.mcp.tools_content import PARENT_TEXT_CAP

    words = "A pinned post is the first thing a new visitor reads " * 10
    cut, truncated = _cap(words, False)
    assert truncated is True and len(cut) <= PARENT_TEXT_CAP
    assert cut.endswith("…") and words.startswith(cut[:-1]) and words[len(cut) - 1] == " "
    assert _cap(words, True) == (words, False)
    assert _cap("short", False) == ("short", False)


def test_list_replies_cuts_a_long_parent_on_a_word_and_flags_it():
    from app.mcp.tools_content import PARENT_TEXT_CAP, _shrink_parents

    words = "A pinned post is the first thing a new visitor reads " * 10
    items = _shrink_parents([{"parent": {"text": words}}, {"parent": {"text": "short"}}, {"parent": None}])
    cut = items[0]["parent"]
    assert cut["text_truncated"] is True and len(cut["text"]) <= PARENT_TEXT_CAP
    assert cut["text"].endswith("…") and words.startswith(cut["text"][:-1])
    assert words[len(cut["text"]) - 1] == " "
    assert items[1]["parent"] == {"text": "short"} and items[2]["parent"] is None
