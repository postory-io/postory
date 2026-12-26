"""The chat's retry takes a post's failed accounts and nothing else, on the real database (05.3).

"Retry post 2" with no time published the whole card: refused for the account it was already live on, or sent early
the one still queued. And a failed Publish now (``publish_tasks``) read "hasn't failed". One read of both delivery
tables (``MoreOps.failed_accounts``) now names the accounts; with a time a failed scheduled delivery is re-armed and an
account only a direct publish failed on is scheduled, the queued ones untouched. "Why did it fail?" reads the same
accounts: a failed Publish now's own reason, for the older graph's op and for the card agent v2 reads. No model is
called, nothing is sent.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY, run_plan
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.services import studio_publish
from app.services.publish.error_summary import public_delivery_error
from app.services.sessions.card_issues import board_locks, card_facts
from tests.factories import make_credit_purchase, make_post, make_publish_task, make_scheduled_post, make_user, \
    make_x_connection
from tests.factories.connections import make_connection
from tests.factories.credits import grant_channels
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

REV = "2026-11-16T08:00:00+00:00"
FAILED = {"lock": None, "failed": True}


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(second=0, microsecond=0)


@pytest.fixture()
def chat(db, fake_redis, monkeypatch):  # noqa: F811
    """A funded user with X @main, X @alt and Threads @th, and a draft written for them."""
    monkeypatch.setattr("app.tasks.publisher.publish_post_task.delay", lambda **kw: SimpleNamespace(id="celery-1"))
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    grant_channels(db, user, 3)
    main = make_x_connection(db, user, platform_user_id="1", platform_username="main")
    alt = make_x_connection(db, user, platform_user_id="2", platform_username="alt")
    threads = make_connection(db, user, platform="threads", platform_username="th")
    draft = make_post(db, user, content="Tea, brewed slowly.", social_connection_id=main.id,
                      per_connection_settings={str(c.id): {"target": True} for c in (alt, threads)})
    db.commit()
    return SimpleNamespace(user=user, main=main, alt=alt, threads=threads, draft=draft)


@pytest.fixture()
def published(monkeypatch) -> list[list[str]]:
    """The accounts of each publish asked, none sent."""
    out: list[list[str]] = []
    monkeypatch.setattr(studio_publish, "publish",
                        lambda _db, _user, _post, accounts, **_kw: out.append(sorted(map(str, accounts))) or [])
    return out


def _state(chat, message: str, items=()) -> dict:
    card = {"id": "p1", "post": chat.draft.content, "parts": [chat.draft.content], "updated_at": REV,
            "saved_revision": REV, "saved_draft_id": str(chat.draft.id), "social_connection_id": str(chat.main.id),
            "per_connection_settings": {str(c.id): {"target": True} for c in (chat.alt, chat.threads)}}
    accounts = [{"id": str(c.id), "platform": c.platform, "username": c.platform_username}
                for c in (chat.main, chat.alt, chat.threads)]
    return {"_turn_message": message, "_timezone": "UTC", "posts": [card], "social_connection_id": str(chat.main.id),
            "social_connection_ids": [a["id"] for a in accounts], CONNECTED_ACCOUNTS_KEY: accounts,
            SCHEDULE_LIST_KEY: list(items)}


def _run(chat, state: dict, where: str, action: str, **op) -> list[dict]:
    target = {"list": "calendar", "post_id": str(chat.draft.id)} if where == "calendar" else \
        {"list": "board", "position": 1}
    plan = SchedulePlan.model_validate({"operations": [{"action": action, **target, **op}]})
    results, _ = run_plan(str(chat.user.id), state, plan)
    return results


def _retry(chat, message: str = "retry it", items=(), action: str = "retry", **op) -> list[dict]:
    return _run(chat, _state(chat, message, items), "calendar" if items else "board", action, **op)


def _item(chat, kind: str = "draft", **extra) -> dict:
    """The draft's own calendar line, as the listing or the search gives it."""
    return {"kind": kind, "post_id": str(chat.draft.id), "connection_id": str(chat.main.id), "at": None,
            "connection_ids": [str(chat.main.id), str(chat.alt.id)], "preview": "Tea", **extra}


def _row(db, chat, account, status="pending", **extra):
    return make_scheduled_post(db, chat.user, chat.draft, account, status=status, **extra)


def _task(db, chat, account, status="failed", **extra):
    return make_publish_task(db, chat.user, post=chat.draft, connection=account, platform=account.platform,
                             status=status, **extra)


@pytest.mark.parametrize("first", ["published", "pending"])
def test_a_retry_with_no_time_publishes_only_the_failed_account(db, chat, published, first):
    """Live on one account, or queued there for later: neither is a reason to refuse or to send it early."""
    other = _row(db, chat, chat.main, first, published_at=_now() if first == "published" else None)
    _row(db, chat, chat.alt, "failed")
    db.commit()

    _retry(chat)

    assert published == [[str(chat.alt.id)]]
    db.expire_all()
    assert db.get(ScheduledPost, other.id).status == first


def test_a_retry_after_a_failed_publish_now_publishes_there_again(db, chat, published):
    _task(db, chat, chat.main)
    db.commit()
    assert not [r for r in _retry(chat) if r["code"] == "not_failed"]
    assert published == [[str(chat.main.id)]]


def test_a_calendar_draft_is_retried_only_where_its_direct_publish_failed(db, chat, published):
    _task(db, chat, chat.alt)
    db.commit()
    _retry(chat, items=[_item(chat)])
    assert published == [[str(chat.alt.id)]]


def test_a_partly_published_calendar_post_is_retried_not_refused_as_gone_out(db, chat, published):
    _row(db, chat, chat.main, "published", published_at=_now())
    _task(db, chat, chat.alt)
    db.commit()
    out = _retry(chat, items=[_item(chat, "published", at=_now().isoformat())])
    assert not out and published == [[str(chat.alt.id)]]


def test_a_post_that_went_out_whole_is_still_refused(db, chat, published):
    _row(db, chat, chat.main, "published", published_at=_now())
    db.commit()
    [result] = _retry(chat, items=[_item(chat, "published", at=_now().isoformat())])
    assert result["code"] == "went_out" and not published


def test_a_retry_naming_a_network_stays_on_it(db, chat, published):
    _task(db, chat, chat.alt)
    _row(db, chat, chat.threads, "failed")
    db.commit()
    _retry(chat, "retry it on Threads", network="threads", network_quote="Threads")
    assert published == [[str(chat.threads.id)]]


def _take_off(db, chat, state: dict, account) -> dict:
    """``account`` unticked, on the card and on its draft: its own version stays, as the picker leaves it."""
    settings = {**chat.draft.per_connection_settings, str(account.id): {"content_override": "Tea for them."}}
    chat.draft.per_connection_settings = settings
    db.commit()
    state["posts"][0]["per_connection_settings"] = settings
    return state


@pytest.mark.parametrize(("where", "timed", "queued"), [  # every two of them together once
    ("board", False, False), ("board", True, True), ("calendar", False, True), ("calendar", True, False)])
def test_a_retry_leaves_out_an_account_taken_off_the_post(db, chat, published, where, timed, queued):
    """Its failure stays when it is unticked: neither a new publish nor its old delivery re-armed."""
    at = (_now() + timedelta(days=2)).replace(hour=10, minute=0)
    if queued:
        off = _row(db, chat, chat.alt, "failed")
    else:
        _task(db, chat, chat.alt)
    _task(db, chat, chat.main)
    when = {"at_local": f"{at:%Y-%m-%dT%H:%M}", "at_quote": f"{at:%B} {at.day} at 10:00"} if timed else {}
    message = f"retry it on {at:%B} {at.day} at 10:00" if timed else "retry it"
    state = _take_off(db, chat, _state(chat, message, [_item(chat)] if where == "calendar" else ()), chat.alt)

    out = _run(chat, state, where, "retry", **when)

    assert all(r["ok"] for r in out), out
    assert published == ([] if timed else [[str(chat.main.id)]])
    db.expire_all()
    sent = {r.social_connection_id for r in db.query(ScheduledPost).filter(ScheduledPost.status == "pending")}
    assert sent == ({chat.main.id} if timed else set())
    assert not queued or db.get(ScheduledPost, off.id).status == "failed"


@pytest.mark.parametrize("where", ["board", "calendar"])
def test_a_failure_only_on_an_account_taken_off_is_said_and_sent_when_named(db, chat, published, where):
    _task(db, chat, chat.threads)
    items = [_item(chat)] if where == "calendar" else ()
    state = _take_off(db, chat, _state(chat, "retry it", items), chat.threads)
    [result] = _run(chat, state, where, "retry")
    assert (result["code"], result["connection_ids"]) == ("failed_off_post", [str(chat.threads.id)]) and not published
    assert [r["code"] for r in _run(chat, state, where, "explain_failure")] == ["failure_explained"]
    state["_turn_message"] = "retry it on Threads"
    _run(chat, state, where, "retry", network="threads", network_quote="Threads")
    assert published == [[str(chat.threads.id)]]


def _shadow(db, chat, state: dict):
    """The card's other copy: what its own Publish now sends (``db_post_id``)."""
    shadow = make_post(db, chat.user, content=chat.draft.content, status="session_shadow",
                       social_connection_id=chat.main.id)
    db.commit()
    state["posts"][0]["db_post_id"] = str(shadow.id)
    return shadow


def test_a_failure_the_other_copy_made_good_never_blocks_the_one_that_failed(db, chat, published):
    state = _state(chat, "retry it")
    shadow = _shadow(db, chat, state)
    make_publish_task(db, chat.user, post=shadow, connection=chat.main, status="failed")
    _row(db, chat, chat.main, "published", published_at=_now())
    _task(db, chat, chat.threads)
    db.commit()
    _run(chat, state, "board", "retry")
    assert published == [[str(chat.threads.id)]]


def test_a_failure_the_other_copy_made_good_is_nothing_to_retry(db, chat, published):
    state = _state(chat, "retry it")
    shadow = _shadow(db, chat, state)
    make_scheduled_post(db, chat.user, shadow, chat.main, status="failed")
    _row(db, chat, chat.main, "published", published_at=_now())
    db.commit()
    assert [r["code"] for r in _run(chat, state, "board", "retry")] == ["not_failed"] and not published


@pytest.mark.parametrize("extra, code", [({"published_part_count": 1}, "partial_delivery"),
                                         ({"failure_code": "outcome_unconfirmed"}, "outcome_unconfirmed")])
def test_one_partly_out_or_unconfirmed_on_the_other_copy_is_still_refused(db, chat, published, extra, code):
    state = _state(chat, "retry it")
    make_publish_task(db, chat.user, post=_shadow(db, chat, state), connection=chat.main, status="failed", **extra)
    _task(db, chat, chat.threads)
    db.commit()
    [result] = _run(chat, state, "board", "retry")
    assert (result["code"], result["connection_ids"]) == (code, [str(chat.main.id)]) and not published


def test_a_failed_line_picked_by_its_number_keeps_its_account(db, chat, published):
    row = _row(db, chat, chat.alt, "failed")
    line = _item(chat, "scheduled", status="failed", at=_now().isoformat(), connection_id=str(chat.alt.id),
                 connection_ids=[str(chat.alt.id)], scheduled_post_id=str(row.id),
                 deliveries=[{"scheduled_post_id": str(row.id), "connection_id": str(chat.alt.id)}])
    state = _take_off(db, chat, _state(chat, "retry 1", [line]), chat.alt)
    plan = SchedulePlan.model_validate({"operations": [{"action": "retry", "list": "calendar", "position": 1}]})
    run_plan(str(chat.user.id), state, plan)
    assert published == [[str(chat.alt.id)]]


@pytest.mark.parametrize("why", ["dismissed", "delivered"])
def test_a_failure_dismissed_or_delivered_since_is_not_retried(db, chat, published, why):
    early = _now() - timedelta(hours=3)
    _task(db, chat, chat.main, created_at=early, attempt_started_at=early, attempted_at=early,
          dismissed_at=_now() if why == "dismissed" else None)
    if why == "delivered":
        _row(db, chat, chat.main, "published", published_at=_now() - timedelta(hours=1))
    db.commit()
    [result] = _retry(chat)
    assert result["code"] == "not_failed" and not published


def test_an_unconfirmed_failure_is_never_sent_again(db, chat):
    from app.services.publish_failure_codes import may_be_live

    code = "outcome_unconfirmed"
    assert may_be_live(code, None)
    _row(db, chat, chat.alt, "failed", failure_code=code)
    db.commit()
    [result] = _retry(chat)
    assert (result["ok"], result["code"]) == (False, "outcome_unconfirmed")
    assert db.query(PublishTask).count() == 0


@pytest.mark.parametrize("op, message", [
    ({"at_local": "2027-03-28T02:30", "at_quote": "tomorrow"}, "retry it tomorrow"),   # a day alone, no hour
    ({"at_quote": "at 2:30 in the night"}, "retry it at 2:30 in the night"),           # an hour that day skips
])
def test_a_time_that_cannot_be_used_is_asked_never_published_now(db, chat, published, op, message):
    _row(db, chat, chat.alt, "failed", scheduled_at=datetime(2027, 3, 28, 1, 0, tzinfo=timezone.utc))
    db.commit()
    [result] = _retry(chat, message, **op)
    assert result["code"] == "needs_time" and not published
    assert db.query(ScheduledPost).one().status == "failed"


@pytest.mark.parametrize("named", [False, True])
def test_a_timed_retry_rearms_one_schedules_the_other_and_leaves_the_queued(db, chat, published, named):
    friday, at = _now() + timedelta(days=5), (_now() + timedelta(days=2)).replace(hour=10, minute=0)
    queued = _row(db, chat, chat.main, scheduled_at=friday)
    failed = _row(db, chat, chat.alt, "failed")
    _task(db, chat, chat.threads)
    db.commit()
    only = {"network": "threads", "network_quote": "Threads"} if named else {}
    message = f"retry it{' on Threads' if named else ''} on {at:%B} {at.day} at 10:00"

    out = _retry(chat, message, at_local=f"{at:%Y-%m-%dT%H:%M}", at_quote=f"{at:%B} {at.day} at 10:00", **only)

    assert all(r["ok"] for r in out) and not published, out
    db.expire_all()
    rows = {r.social_connection_id: r for r in db.query(ScheduledPost).all()}
    assert db.query(ScheduledPost).count() == 3  # each account once
    assert (rows[chat.main.id].id, rows[chat.main.id].status) == (queued.id, "pending")
    assert rows[chat.main.id].scheduled_at == friday
    assert (rows[chat.threads.id].status, rows[chat.threads.id].scheduled_at) == ("pending", at)
    assert rows[chat.alt.id].id == failed.id
    assert rows[chat.alt.id].status == ("failed" if named else "pending")
    assert named or rows[chat.alt.id].scheduled_at == at


def test_a_failed_publish_now_is_marked_failed_on_its_card(db, chat):
    """The board the agent reads says it, unless the account was queued again or got the post since."""
    _task(db, chat, chat.main)
    _task(db, chat, chat.alt)
    _row(db, chat, chat.alt)
    db.commit()
    card = {"id": "p1", "saved_draft_id": str(chat.draft.id)}
    locks = board_locks(db, chat.user, [card, {"id": "p2"}])
    assert locks["p1"][str(chat.main.id)] == FAILED
    assert locks["p1"][str(chat.alt.id)]["lock"] == "queued"
    assert set(locks) == {"p1"}


def _why(chat, items=(), message: str = "why did it fail?", **op) -> list[dict]:
    return _retry(chat, message, items, action="explain_failure", **op)


@pytest.mark.parametrize("line", [None, "draft", "published"])
def test_why_a_publish_now_failed_is_its_own_reason(db, chat, line):
    """On the board, on its calendar draft, and on a post that went out on the other account."""
    ran = _now() - timedelta(hours=1)
    _task(db, chat, chat.alt, failure_code="rate_limited", last_error="429 raw words", attempted_at=ran)
    if line == "published":
        _row(db, chat, chat.main, "published", published_at=_now())
    db.commit()
    [result] = _why(chat, [_item(chat, line, at=_now().isoformat())] if line else ())
    assert (result["code"], result["connection_ids"], result["scheduled_post_ids"]) == (
        "failure_explained", [str(chat.alt.id)], [])
    assert result["params"] == {"failure_code": "rate_limited", "reconnect": False,
                                "reason": public_delivery_error("rate_limited", "429 raw words")}
    assert datetime.fromisoformat(result["at"]) == ran


def test_why_it_failed_gives_each_account_its_reason_and_a_named_one_alone(db, chat):
    _row(db, chat, chat.threads, "failed", failure_code="auth", last_error="revoked")
    _task(db, chat, chat.alt, failure_code="media_unavailable", last_error="gone")
    db.commit()
    codes = {r["connection_ids"][0]: r["params"]["failure_code"] for r in _why(chat)}
    assert codes == {str(chat.threads.id): "auth", str(chat.alt.id): "media_unavailable"}
    [one] = _why(chat, message="why did it fail on Threads?", network="threads", network_quote="Threads")
    assert one["connection_ids"] == [str(chat.threads.id)]


def test_a_failed_publish_now_queued_again_since_is_no_failure_to_explain(db, chat):
    _task(db, chat, chat.main, failure_code="rate_limited", last_error="429")
    _row(db, chat, chat.main)
    db.commit()
    assert [r["code"] for r in _why(chat)] == ["no_failure"]


def test_the_card_the_agent_reads_says_why_each_account_failed(db, chat):
    _task(db, chat, chat.main, failure_code="rate_limited", last_error="429 raw words")
    _row(db, chat, chat.threads, "failed", failure_code="media_unavailable", last_error="gone")
    _task(db, chat, chat.alt, failure_code="rate_limited", last_error="429")
    _row(db, chat, chat.alt)  # queued again since
    db.commit()
    [fact] = card_facts(db, chat.user, {**_state(chat, "why did it fail?"), "_user_id": str(chat.user.id)})
    errors = {a["id"]: a.get("error") for a in fact["accounts"]}
    assert errors == {str(chat.main.id): public_delivery_error("rate_limited", "429 raw words"),
                      str(chat.threads.id): public_delivery_error("media_unavailable", "gone"), str(chat.alt.id): None}
