"""This copy linked to an account on Postory Cloud: posts, files and their changes, both ways."""

import io
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from app.models.media_asset import MediaAsset
from app.models.post import Post
from app.models.post_label import PostLabel
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.models.sync import SyncAlias, SyncChange
from app.models.user import User
from app.services import post_labels, posts
from app.services.cloud_link import link as links
from app.services.cloud_link import sync
from app.services.sync import documents, journal
from tests.factories import make_connection, make_post, make_post_media, make_publish_task, make_scheduled_post
from tests.support.cloud_home import content, home, soon  # noqa: F401  (fixture import)
from tests.support.concurrency import RACE_MARKS, second_session
from tests.support.fakes.postory_cloud import delivery
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = RACE_MARKS


# Linking ---------------------------------------------------------------------------------
def test_linking_shows_the_clouds_accounts_and_takes_what_is_there(home):
    label = home.cloud.put("label", {"name": "News", "color": "idle"})
    post = home.cloud.put("post", content(home.cloud.main, "from there", labels=[label]),
                          deliveries=[delivery(home.cloud.main, documents.moment(soon()))], status="scheduled")
    home.sync()
    row = home.connection(home.cloud.main)
    assert (row.auth_version, row.platform_username, row.token_status) == ("cloud", "anna", "valid")
    here = home.get(Post, post)
    assert (here.content, here.status, str(here.social_connection_id)) == ("from there", "scheduled", home.cloud.main)
    assert [item.name for item in home.db.query(PostLabel).filter_by(user_id=home.user.id)] == ["News"]
    waiting = home.db.query(ScheduledPost).filter_by(post_id=here.id).one()
    assert (waiting.status, waiting.created_via) == ("pending", "cloud")
    home.cloud.calls.clear()
    home.sync(2)
    assert home.pushes() == home.pushes("label") == [], "what came from there does not go back"


def test_what_is_here_already_goes_there_and_settles(home):
    post_labels.create_label(home.db, home.user.id, "News", "idle")
    post = make_post(home.db, home.user, content="a draft of mine")
    home.db.commit()
    home.sync()
    assert home.cloud.content("post", post.id)["parts"][0]["text"] == "a draft of mine"
    home.cloud.calls.clear()
    home.sync(2)
    assert home.pushes() == home.pushes("label") == []


def test_an_account_connected_here_is_not_shown_twice(home):
    own = make_connection(home.db, home.user, platform="x", platform_user_id="77")
    home.db.commit()
    there = home.cloud.account("x", platform_user_id="77")
    home.sync()
    assert home.connection(there) is None and home.connection(own.id).auth_version != "cloud"
    shown = {row["id"]: row["problem"] for row in links.view(home.db, home.user)["accounts"]}
    assert shown == {home.cloud.main: None, there: "connected_here"}
    home.cloud.accounts = home.cloud.accounts[:1]
    home.sync()
    assert home.connection(own.id) is not None


def test_a_post_of_an_account_connected_here_never_leaves(home):
    own = make_connection(home.db, home.user, platform="x")
    home.db.commit()
    post, _ = home.schedule(own.id, "mine alone")
    home.sync()
    assert ("post", str(post.id)) not in home.cloud.docs
    assert str(own.id) not in str(home.cloud.calls)


def test_the_cloud_is_told_the_release_at_the_link_and_once_after_an_update(home, monkeypatch):
    from app.config import settings

    home.cloud.calls.clear()
    home.sync()
    assert ("POST", "/link") not in home.cloud.calls
    monkeypatch.setattr(settings, "app_version", "9.9.9")
    home.sync(2)
    assert home.cloud.calls.count(("POST", "/link")) == 1 and home.link().state["version"] == "9.9.9"


def test_unlinking_keeps_what_is_here_and_takes_the_accounts(home):
    post = home.cloud.put("post", content(home.cloud.main, "from there"))
    home.sync()
    links.disconnect(home.db, home.user)
    assert home.link() is None and home.connection(home.cloud.main) is None
    assert home.get(Post, post).content == "from there"
    assert home.db.query(SyncAlias).filter_by(user_id=home.user.id).count() == 0
    assert home.cloud.calls[-1] == ("DELETE", "/link")


def test_another_account_gets_what_is_here_only_once_sync_is_turned_on(home, monkeypatch):
    home.cloud.put("post", content(home.cloud.main, "from the first"))
    home.sync()
    links.disconnect(home.db, home.user)
    draft = make_post(home.db, home.user, content="written while unlinked")
    home.db.commit()
    about = home.cloud.about
    monkeypatch.setattr(home.cloud, "about", lambda: {**about(), "email": "bob@example.com"})
    links.connect(home.db, home.user, "pst_other")  # another account
    assert home.link().sync_content is False
    home.sync(2)
    assert ("post", str(draft.id)) not in home.cloud.docs
    links.choose(home.db, home.user, sync_content=True)
    home.sync(2)
    assert home.cloud.content("post", draft.id)["parts"][0]["text"] == "written while unlinked"


def test_a_new_key_of_the_same_account_keeps_the_link_whatever_its_email(home, monkeypatch):
    post = home.cloud.put("post", content(home.cloud.main, "from there"))
    about = home.cloud.about
    monkeypatch.setattr(home.cloud, "about", lambda: {**about(), "id": "acc-1"})
    home.sync()
    paired = home.db.query(SyncAlias).filter_by(user_id=home.user.id).count()
    monkeypatch.setattr(home.cloud, "about", lambda: {**about(), "id": "acc-1", "email": "anna@new.example.com"})
    links.connect(home.db, home.user, "pst_rotated")
    assert home.link().sync_content is True and home.connection(home.cloud.main) is not None
    assert home.db.query(SyncAlias).filter_by(user_id=home.user.id).count() == paired > 0
    assert home.get(Post, post).content == "from there"


def test_a_copy_with_nothing_yet_links_with_sync_on(home):
    links.disconnect(home.db, home.user)
    links.connect(home.db, home.user, "pst_key")
    assert home.link().sync_content is True


def test_a_linked_user_can_be_deleted(home):
    home.schedule(home.cloud.main)
    home.sync()
    from app.services.auth import purge_user_data

    user_id = home.user.id
    purge_user_data(home.db, home.user)
    assert home.db.query(User).filter_by(id=user_id).count() == 0
    assert home.db.query(SyncChange).filter_by(user_id=user_id).count() == 0


# Deliveries ------------------------------------------------------------------------------
def test_a_scheduled_post_goes_out_from_the_cloud_and_its_outcome_comes_back(home):
    post, row = home.schedule(home.cloud.main)
    home.sync()
    there = home.cloud.docs[("post", str(post.id))]["deliveries"]
    assert [(d["id"], d["status"]) for d in there] == [(str(row.id), "pending")]
    assert home.get(ScheduledPost, row.id).status == "pending"
    home.cloud.sent(post.id)
    home.sync()
    out = home.get(ScheduledPost, row.id)
    assert (out.status, out.platform_post_url) == ("published", "https://threads.net/1")
    assert home.get(Post, post.id).status == "archived"
    home.cloud.calls.clear()
    home.sync(2)
    assert home.pushes() == []


def test_a_link_made_again_brings_back_what_the_cloud_still_sends(home):
    # Unlinked and linked again (content sync off: the copy holds posts), a post queued on the cloud's
    # account read as a draft here, even once it was out, and could be queued a second time.
    post, row = home.schedule(home.cloud.main)
    post_id, row_id = post.id, row.id
    home.sync()
    links.disconnect(home.db, home.user)
    assert home.get(Post, post_id).status == "draft"
    links.connect(home.db, home.user, "pst_key")
    assert home.link().sync_content is False
    home.sync(2)
    back = home.get(ScheduledPost, row_id)
    assert back is not None and back.status == "pending"
    assert home.get(Post, post_id).status == "scheduled"
    home.cloud.sent(post_id)
    home.sync()
    assert home.get(ScheduledPost, row_id).status == "published"
    assert home.get(Post, post_id).status == "archived"
    assert len(home.cloud.docs[("post", str(post_id))]["deliveries"]) == 1


def test_a_lost_answer_is_asked_again_and_queued_once(home):
    post, row = home.schedule(home.cloud.main)
    home.sync()
    at = soon(90)
    home.db.execute(text("UPDATE scheduled_posts SET scheduled_at = :t WHERE id = :i"), {"t": at, "i": str(row.id)})
    home.db.commit()
    real = home.cloud.push

    def lose(change):
        home.cloud.push = real
        home.cloud.lose_answers = True
        return real(change)

    home.cloud.push = lose
    home.sync()
    assert home.link().error_code == "cloud_unreachable"
    home.sync(2)
    assert home.link().error_code is None
    there = home.cloud.docs[("post", str(post.id))]["deliveries"]
    assert [(d["id"], d["at"]) for d in there] == [(str(row.id), documents.moment(at))]


def test_a_cancel_here_takes_it_out_there_and_a_new_time_there_comes_here(home):
    post, row = home.schedule(home.cloud.main)
    home.sync()
    home.cloud.docs[("post", str(post.id))]["deliveries"][0]["at"] = documents.moment(at := soon(500))
    home.cloud._note("post", str(post.id))
    home.sync()
    assert home.get(ScheduledPost, row.id).scheduled_at == at
    home.db.execute(text("DELETE FROM scheduled_posts WHERE id = :i"), {"i": str(row.id)})
    home.db.execute(text("UPDATE posts SET status = 'draft' WHERE id = :i"), {"i": str(post.id)})
    home.db.commit()
    home.sync(2)
    assert home.cloud.docs[("post", str(post.id))]["deliveries"] == []
    assert home.get(Post, post.id).status == "draft"


def test_without_content_sync_a_cancel_here_still_reaches_the_cloud(home):
    links.choose(home.db, home.user, sync_content=False)
    post, row = home.schedule(home.cloud.main)
    home.sync()
    assert [d["status"] for d in home.cloud.docs[("post", str(post.id))]["deliveries"]] == ["pending"]
    home.db.execute(text("DELETE FROM scheduled_posts WHERE id = :i"), {"i": str(row.id)})
    home.db.execute(text("UPDATE posts SET status = 'draft' WHERE id = :i"), {"i": str(post.id)})
    home.db.commit()
    home.sync(2)
    assert home.cloud.docs[("post", str(post.id))]["deliveries"] == []


def test_a_delivery_taken_out_there_goes_here(home):
    post, row = home.schedule(home.cloud.main)
    home.sync()
    doc = home.cloud.docs[("post", str(post.id))]
    doc["deliveries"], doc["status"] = [], "draft"
    home.cloud._note("post", str(post.id))
    home.sync(2)
    assert home.get(ScheduledPost, row.id) is None and home.get(Post, post.id).status == "draft"
    assert home.cloud.docs[("post", str(post.id))]["deliveries"] == []


def test_a_refused_delivery_fails_here_with_the_reason(home):
    home.cloud.refuses_deliveries[home.cloud.main] = ("subscription_required", "Choose a plan to publish.")
    post, row = home.schedule(home.cloud.main)
    home.sync()
    failed = home.get(ScheduledPost, row.id)
    assert (failed.status, failed.failure_code) == ("failed", "cloud_plan_needed")
    assert failed.last_error == "Choose a plan to publish."


def test_publish_now_goes_at_once_and_reports(home):
    post = make_post(home.db, home.user, content="now", social_connection_id=uuid.UUID(home.cloud.main))
    task = make_publish_task(home.db, home.user, post=post, connection=home.connection(home.cloud.main),
                             platform="threads", status="publishing", celery_task_id=uuid.uuid4().hex)
    home.db.commit()
    home.sync()
    ask = home.pushes()[0]["deliveries"]["set"][0]
    assert (ask["id"], ask["now"]) == (str(task.id), True)
    home.cloud.sent(post.id)
    home.sync()
    done = home.get(PublishTask, task.id)
    assert (done.status, done.platform_post_url) == ("success", "https://threads.net/1")


def test_an_unreachable_cloud_is_waited_for_then_the_user_is_told(home):
    home.cloud.down = True
    _, near = home.schedule(home.cloud.main, "near", at=soon(-2))
    _, late = home.schedule(home.cloud.main, "late", at=soon(-40))
    home.sync()
    assert home.link().error_code == "cloud_unreachable"
    assert home.get(ScheduledPost, near.id).status == "pending"
    failed = home.get(ScheduledPost, late.id)
    assert (failed.status, failed.failure_code) == ("failed", "cloud_unreachable")


def test_a_stopped_key_stops_the_link_until_a_new_one(home):
    home.cloud.key_stopped = True
    home.sync()
    assert home.link().error_code == "cloud_key_refused"
    home.cloud.key_stopped = False
    links.connect(home.db, home.user, "pst_other")
    home.sync()
    assert home.link().error_code is None and home.link().key == "pst_other"


def test_a_post_due_now_does_not_wait_for_the_rest(home):
    for number in range(3):
        home.cloud.put("post", content(home.cloud.main, f"old {number}"))
    home.cloud.file(PNG, "long.png")
    post, _ = home.schedule(home.cloud.main, "due", at=soon(1))
    home.cloud.calls.clear()
    home.sync()
    names = [name for name, _ in home.cloud.calls]
    assert names.index("push") < names.index("fetch_file") and home.pushes()[0]["key"] == str(post.id)
    assert len([p for p in home.pushes() if p["key"] == str(post.id)]) == 1


def test_a_series_the_cloud_does_not_run_ends_here_with_the_reason(home):
    home.cloud.refuses_repeats = "Repeats need a paid plan."
    post, row = home.schedule(home.cloud.main, repeat_interval="1w")
    home.sync()
    assert home.get(Post, post.id).repeat_interval is None
    assert home.alias("post", post.id).error_message == "Repeats need a paid plan."
    home.cloud.calls.clear()
    home.sync()
    assert home.pushes() == [] and home.get(ScheduledPost, row.id).status == "pending"


def test_only_one_exchange_runs_at_a_time(home):
    with sync._only_one(home.user.id) as mine:
        home.db.execute(text("UPDATE cloud_links SET next_at = now() WHERE user_id = :u"), {"u": str(home.user.id)})
        home.db.commit()
        assert mine and sync.run(home.db, home.user.id) is False
    assert sync.run(home.db, home.user.id) is True
    assert sync.run(home.db, home.user.id) is False, "not due again at once"
    sync.kick(home.db, home.user.id)
    assert sync.run(home.db, home.user.id) is True


# Edits -------------------------------------------------------------------------------------
def test_an_edit_goes_each_way(home):
    post = home.cloud.put("post", content(home.cloud.main, "one"))
    home.sync()
    home.write(post, "two")
    home.sync()
    assert home.cloud.content("post", post)["parts"][0]["text"] == "two"
    home.cloud.put("post", content(home.cloud.main, "three"), row_id=post)
    home.sync()
    assert home.get(Post, post).content == "three"


@pytest.mark.parametrize("last", ["here", "there"])
def test_edited_on_both_sides_the_later_stands_and_the_other_is_kept(home, last):
    post = home.cloud.put("post", content(home.cloud.main, "one"))
    home.sync()
    there = lambda: home.cloud.put("post", content(home.cloud.main, "there"), row_id=post)  # noqa: E731
    here = lambda: home.write(post, "here")  # noqa: E731
    for edit in ((there, here) if last == "here" else (here, there)):
        edit()
    # Edits a few milliseconds apart are a coin toss: a minute apart, which one is later is plain.
    if last == "here":
        home.cloud.docs[("post", post)]["at"] -= 60
    else:
        home.db.execute(text("UPDATE sync_changes SET changed_at = changed_at - interval '60 seconds' "
                             "WHERE row_id = :i"), {"i": post})
        home.db.commit()
    home.sync(3)
    words = {row.content for row in home.db.query(Post).filter_by(user_id=home.user.id)}
    assert home.get(Post, post).content == last and words == {"here", "there"}
    assert home.cloud.content("post", post)["parts"][0]["text"] == last
    assert home.db.query(Post).filter_by(user_id=home.user.id).count() == 2


def test_a_caption_for_one_account_edited_on_both_sides_is_kept_too(home):
    main = home.cloud.main
    post = home.cloud.put("post", content(main, "same", settings={main: {"content": "first"}}))
    home.sync()
    home.cloud.put("post", content(main, "same", settings={main: {"content": "there"}}), row_id=post)
    home.cloud.docs[("post", post)]["at"] -= 60
    home.db.execute(text("UPDATE posts SET per_connection_settings = CAST(:s AS json) WHERE id = :i"),
                    {"s": f'{{"{main}": {{"content": "here"}}}}', "i": post})
    home.db.commit()
    home.sync(3)
    captions = {row.per_connection_settings[main]["content"]
                for row in home.db.query(Post).filter_by(user_id=home.user.id)}
    assert captions == {"here", "there"}


def test_an_edit_here_while_the_clouds_version_comes_in_is_not_overwritten(home, monkeypatch):
    from app.services.cloud_link import records

    post = home.cloud.put("post", content(home.cloud.main, "one"))
    home.sync()
    home.cloud.put("post", content(home.cloud.main, "there"), row_id=post)
    home.cloud.docs[("post", post)]["at"] -= 60
    real, typed = records.bring_needs, []

    def slow_download(x, doc):
        if not typed:  # the user saves while the cloud's files are still on their way
            typed.append(home.write(post, "typed meanwhile"))
        return real(x, doc)

    monkeypatch.setattr(records, "bring_needs", slow_download)
    home.sync(3)
    words = {row.content for row in home.db.query(Post).filter_by(user_id=home.user.id)}
    assert home.get(Post, post).content == "typed meanwhile" and words == {"typed meanwhile", "there"}


def test_deletes_go_each_way(home):
    one, two = (home.cloud.put("post", content(home.cloud.main, w)) for w in ("one", "two"))
    label = home.cloud.put("label", {"name": "News", "color": "idle"})
    home.sync()
    posts.delete_post(home.db, home.user, uuid.UUID(one))
    home.cloud.drop("post", two)
    home.cloud.drop("label", label)
    home.sync(2)
    assert ("post", one) not in home.cloud.docs and home.get(Post, two) is None
    assert home.db.query(PostLabel).filter_by(user_id=home.user.id).count() == 0
    assert home.db.query(SyncAlias).filter_by(user_id=home.user.id).count() == 0


def test_deleted_there_but_edited_here_it_lives(home):
    post = home.cloud.put("post", content(home.cloud.main, "one"))
    home.sync()
    home.cloud.drop("post", post)
    home.write(post, "still needed")
    home.sync(2)
    assert home.cloud.content("post", post)["parts"][0]["text"] == "still needed"


def test_a_refused_post_says_why_and_goes_once_it_is_fixed(home):
    home.cloud.refuses["too much"] = ("validation_failed", "This is too long.")
    post = make_post(home.db, home.user, content="too much")
    home.db.commit()
    home.sync()
    said = links.view(home.db, home.user)
    assert (said["refused_count"], said["refused"][0]["message"]) == (1, "This is too long.")
    home.write(post.id, "shorter")
    home.sync()
    assert home.cloud.content("post", post.id)["parts"][0]["text"] == "shorter"
    assert links.view(home.db, home.user)["refused_count"] == 0


def test_a_post_moved_to_an_account_here_leaves_the_cloud(home):
    own = make_connection(home.db, home.user, platform="x")
    home.db.commit()
    post, row = home.schedule(home.cloud.main)
    home.sync()
    home.db.execute(text("DELETE FROM scheduled_posts WHERE id = :i"), {"i": str(row.id)})
    home.db.execute(text("UPDATE posts SET social_connection_id = :c WHERE id = :i"), {"c": str(own.id), "i": str(post.id)})
    make_scheduled_post(home.db, home.user, post, own, scheduled_at=soon())
    home.db.commit()
    home.sync(2)
    assert ("post", str(post.id)) not in home.cloud.docs and home.get(Post, post.id).status == "scheduled"


def test_a_post_edited_there_stays_there_when_it_moves_to_an_account_here(home):
    own = make_connection(home.db, home.user, platform="x")
    home.db.commit()
    post, row = home.schedule(home.cloud.main)
    home.sync()
    doc = home.cloud.docs[("post", str(post.id))]
    home.cloud.put("post", {**doc["content"], "parts": [{**doc["content"]["parts"][0], "text": "edited there"}]},
                   row_id=post.id, status=doc["status"])
    home.db.execute(text("DELETE FROM scheduled_posts WHERE id = :i"), {"i": str(row.id)})
    home.db.execute(text("UPDATE posts SET social_connection_id = :c WHERE id = :i"), {"c": str(own.id), "i": str(post.id)})
    make_scheduled_post(home.db, home.user, post, own, scheduled_at=soon())
    home.db.commit()
    home.sync(2)
    assert home.cloud.content("post", post.id)["parts"][0]["text"] == "edited there"
    assert home.cloud.docs[("post", str(post.id))]["deliveries"] == []


def test_a_post_deleted_here_while_the_clouds_version_comes_in_stays_deleted(home, monkeypatch):
    from app.services.cloud_link import records

    post = home.cloud.put("post", content(home.cloud.main, "one"))
    home.sync()
    home.cloud.put("post", content(home.cloud.main, "there"), row_id=post)
    real, done = records.bring_needs, []

    def slow_download(x, doc):
        if not done:
            done.append(posts.delete_post(home.db, home.user, uuid.UUID(post)))
        return real(x, doc)

    monkeypatch.setattr(records, "bring_needs", slow_download)
    home.sync()
    assert home.get(Post, post) is None


def test_which_edit_is_later_is_read_before_the_files_come(home, monkeypatch):
    from app.services.cloud_link import exchange, records

    post = home.cloud.put("post", content(home.cloud.main, "one"))
    home.sync()
    home.write(post, "here, older")
    home.db.execute(text("UPDATE sync_changes SET changed_at = changed_at - interval '30 seconds' "
                         "WHERE row_id = :i"), {"i": post})
    home.db.commit()
    home.cloud.put("post", content(home.cloud.main, "there, newer"), row_id=post)
    clock, real = [0.0], records.bring_needs

    def slow_download(x, doc):
        clock[0] = 60.0  # a minute of downloading
        return real(x, doc)

    monkeypatch.setattr(exchange.time, "monotonic", lambda real_clock=exchange.time.monotonic: real_clock() + clock[0])
    monkeypatch.setattr(records, "bring_needs", slow_download)
    home.sync(3)
    assert home.cloud.content("post", post)["parts"][0]["text"] == "there, newer"
    assert home.get(Post, post).content == "there, newer"


def test_without_content_sync_a_label_put_off_waits_until_it_is_on(home):
    label = home.cloud.put("label", {"name": "News", "color": "idle"})
    home.sync()
    home.db.execute(text("UPDATE sync_aliases SET retry_at = now() - interval '1 minute' WHERE remote_id = :i"),
                    {"i": label})
    home.db.commit()
    links.choose(home.db, home.user, sync_content=False)
    home.cloud.calls.clear()
    home.sync()
    assert home.pushes("label") == []
    assert home.db.query(SyncAlias).filter_by(user_id=home.user.id, kind="label").one().retry_at is not None


def test_without_content_sync_a_draft_deleted_here_stays_there_and_a_delivered_one_goes(home):
    draft = home.cloud.put("post", content(home.cloud.main, "keep me there"))
    post, _ = home.schedule(home.cloud.main)
    home.sync()
    links.choose(home.db, home.user, sync_content=False)
    posts.delete_post(home.db, home.user, uuid.UUID(draft))
    posts.delete_post(home.db, home.user, post.id)
    home.sync(2)
    assert home.cloud.content("post", draft)["parts"][0]["text"] == "keep me there"
    assert ("post", str(post.id)) not in home.cloud.docs
    links.choose(home.db, home.user, sync_content=True)
    home.sync(2)
    assert ("post", draft) in home.cloud.docs


def test_without_content_sync_only_posts_for_the_clouds_accounts_travel(home):
    links.choose(home.db, home.user, sync_content=False)
    draft = make_post(home.db, home.user, content="stays here")
    post_labels.create_label(home.db, home.user.id, "Mine", "idle")
    there = home.cloud.put("post", content(home.cloud.main, "stays there"))
    post, _ = home.schedule(home.cloud.main)
    home.sync(2)
    assert ("post", str(draft.id)) not in home.cloud.docs and home.get(Post, there) is None
    assert home.pushes("label") == [] and ("post", str(post.id)) in home.cloud.docs
    links.choose(home.db, home.user, sync_content=True)
    home.sync()
    assert ("post", str(draft.id)) in home.cloud.docs and home.get(Post, there).content == "stays there"
    # Turned off again, what travelled before stays where it is too.
    links.choose(home.db, home.user, sync_content=False)
    home.sync()
    home.db.execute(text("UPDATE post_labels SET name = 'Renamed' WHERE user_id = :u"), {"u": str(home.user.id)})
    home.db.commit()
    home.cloud.calls.clear()
    home.sync(2)
    assert home.pushes("label") == []


# Files -----------------------------------------------------------------------------------
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7\x9a\xa0\xa0\x00\x00\x00\x00IEND\xaeB`\x82")


def _save(home, raw=PNG, name="a.png"):
    from app.services import media_library_uploads

    asset, _ = media_library_uploads.save_file(
        home.db, home.user, io.BytesIO(raw), file_name=name, mime_type="image/png", source="upload")
    return asset


def test_files_go_with_their_posts_each_way(home):
    folder = home.cloud.put("folder", {"name": "Trips", "parent": None})
    file = home.cloud.file(PNG, "sea.png", folder=folder, alt="The sea")
    part = {"id": None, "text": "look", "delay": None, "files": [{"id": str(uuid.uuid4()), "asset": file, "alt": None}]}
    post = home.cloud.put("post", content(home.cloud.main, parts=[part]))
    home.sync()
    held = home.db.query(MediaAsset).filter_by(user_id=home.user.id).one()
    assert (held.file_name, held.alt_text, held.file_size) == ("sea.png", "The sea", len(PNG))
    assert held.folder_id is not None and home.get(Post, post).media[0].asset_id == held.id

    mine = _save(home, PNG + b"2", "mine.png")
    written = make_post(home.db, home.user, content="mine", social_connection_id=uuid.UUID(home.cloud.main))
    make_post_media(home.db, written, asset_id=mine.id, r2_key=mine.r2_key, public_url=mine.public_url)
    home.db.commit()
    home.sync()
    there = home.cloud.content("post", written.id)["parts"][0]["files"][0]["asset"]
    assert home.cloud.files[there][0] == PNG + b"2" and there != str(mine.id)
    home.cloud.calls.clear()
    home.sync(2)
    assert not [c for c in home.cloud.calls if c[0] in ("push", "send_file", "fetch_file")]


def test_room_freed_here_takes_nothing_there(home):
    file = home.cloud.file(PNG, "sea.png")
    home.sync()
    held = home.db.query(MediaAsset).filter_by(user_id=home.user.id).one()
    journal.sweeping(home.db)
    home.db.query(MediaAsset).filter_by(id=held.id).update({MediaAsset.deleted_at: datetime.now(timezone.utc)})
    home.db.commit()
    home.sync(2)
    assert ("media", file) in home.cloud.docs
    # Its folder deleted later moves the marked row too: still no delete of the user's.
    home.db.query(MediaAsset).filter_by(id=held.id).update({MediaAsset.folder_id: None, MediaAsset.sort_rank: None})
    home.db.commit()
    home.sync(2)
    assert ("media", file) in home.cloud.docs


def test_a_file_the_user_deletes_here_goes_there(home):
    from app.services import media_library

    file = home.cloud.file(PNG, "sea.png")
    home.sync()
    held = home.db.query(MediaAsset).filter_by(user_id=home.user.id).one()
    media_library.delete_asset(home.db, home.user.id, held.id, force=True)
    home.sync(2)
    assert ("media", file) not in home.cloud.docs


def test_a_page_read_before_a_hand_over_does_not_undo_it(home):  # noqa: F811
    label = home.cloud.put("label", {"name": "News", "color": "idle"})
    post = home.cloud.put("post", content(home.cloud.main, "one"), status="scheduled",
                          deliveries=[delivery(home.cloud.main, documents.moment(soon(90)))])
    home.sync()
    home.cloud.put("label", {"name": "Newer", "color": "idle"}, row_id=label)
    home.cloud.put("post", content(home.cloud.main, "one", comment="there"), row_id=post, status="scheduled")
    home.write(post, "two")
    home.cloud.docs[("post", post)]["at"] -= 60  # a minute apart: which edit is later is plain
    at = soon(5)
    home.db.execute(text("UPDATE scheduled_posts SET scheduled_at = :t WHERE post_id = :i"), {"t": at, "i": post})
    home.db.commit()
    home.sync(2)
    doc = home.cloud.docs[("post", post)]
    here = home.db.query(ScheduledPost).filter_by(post_id=uuid.UUID(post)).one()
    assert here.scheduled_at == at and doc["deliveries"][0]["at"] == documents.moment(at)
    assert home.get(Post, post).content == doc["content"]["parts"][0]["text"] == "two"


def test_a_file_storage_will_not_serve_holds_its_post_alone(home):
    file = home.cloud.file(PNG, "sea.png")
    home.cloud.stuck.add(f"https://cloud/{file}")
    part = {"id": None, "text": "look", "delay": None, "files": [{"id": str(uuid.uuid4()), "asset": file, "alt": None}]}
    held_back = home.cloud.put("post", content(home.cloud.main, parts=[part]))
    other = home.cloud.put("post", content(home.cloud.main, words="plain"))
    home.sync()
    assert home.link().error_code is None and home.get(Post, other) is not None
    assert home.get(Post, held_back) is None and home.alias("post", held_back).error_code == "sync_file_stuck"

    home.cloud.stuck.clear()
    home.alias("post", held_back).retry_at = datetime.now(timezone.utc)
    home.db.commit()
    home.sync()
    assert home.get(Post, held_back).media[0].asset_id is not None


def test_the_key_is_not_sent_in_clear(home, monkeypatch):
    from app.config import settings
    from app.services.coded_http_error import CodedHTTPException

    monkeypatch.setattr(settings, "postory_cloud_url", "http://postory.io")
    home.cloud.calls.clear()
    with pytest.raises(CodedHTTPException) as no:
        links.connect(home.db, home.user, "pst_key")
    assert no.value.code == "cloud_url_in_clear" and not home.cloud.calls


def test_a_first_push_asked_again_does_not_write_over_an_edit_there(home):
    post = make_post(home.db, home.user, content="here", status="draft")
    home.db.commit()
    home.cloud.lose_pushes = 1
    home.sync()
    assert home.cloud.content("post", post.id)["parts"][0]["text"] == "here"
    home.cloud.put("post", content(None, "edited there"), row_id=post.id)
    home.sync(3)
    assert home.cloud.content("post", post.id)["parts"][0]["text"] == "edited there"
    assert home.get(Post, post.id).content == "edited there"


def test_an_edit_here_after_the_last_look_is_not_overwritten(home, monkeypatch):
    """Saved between the look at the post's version and its lock: ``deliveries.settle`` commits there."""
    from app.services.cloud_link import deliveries

    post = home.cloud.put("post", content(home.cloud.main, "one"))
    home.sync()
    home.cloud.put("post", content(home.cloud.main, "there"), row_id=post)
    home.cloud.docs[("post", post)]["at"] -= 60
    real, typed = deliveries.settle, []

    def settle(*args):
        if not typed:
            typed.append(home.write(post, "typed meanwhile"))
        return real(*args)

    monkeypatch.setattr(deliveries, "settle", settle)
    home.sync(3)
    words = {row.content for row in home.db.query(Post).filter_by(user_id=home.user.id)}
    assert home.get(Post, post).content == "typed meanwhile" and words == {"typed meanwhile", "there"}


# The second look of 12-24 ------------------------------------------------------------------
def test_a_file_the_clouds_library_has_no_room_for_stops_nothing_else(home):
    home.cloud.refuses["big.png"] = ("media_library_full", "Your media library is full.")
    _save(home, name="big.png")
    kept, row = home.schedule(home.cloud.main, "for tomorrow", at=soon(1500))
    home.sync()
    assert home.link().error_code is None
    assert [d["id"] for d in home.cloud.docs[("post", str(kept.id))]["deliveries"]] == [str(row.id)]
    said = home.db.query(SyncAlias).filter_by(user_id=home.user.id, kind="media").one()
    assert (said.error_code, said.error_message) == ("media_library_full", "Your media library is full.")
    assert said.retry_at is not None
    # A cancel here still reaches the cloud, so it does not go out after all.
    home.db.execute(text("UPDATE scheduled_posts SET status = 'cancelled' WHERE id = :i"), {"i": str(row.id)})
    home.db.commit()
    home.sync()
    assert home.cloud.docs[("post", str(kept.id))]["deliveries"] == []


def test_content_sync_turned_on_while_an_exchange_runs_reads_everything_again(home, monkeypatch):
    links.choose(home.db, home.user, sync_content=False)
    label = home.cloud.put("label", {"name": "News", "color": "idle"})
    real = home.cloud.changes

    def meanwhile(cursor):
        monkeypatch.setattr(home.cloud, "changes", real)
        answer = real(cursor)
        with second_session() as other:
            links.choose(other, other.get(User, home.user.id), sync_content=True)
        return answer

    home.sync()
    assert home.db.query(PostLabel).filter_by(user_id=home.user.id).count() == 0
    home.cloud._note("label", label)
    monkeypatch.setattr(home.cloud, "changes", meanwhile)
    home.sync()
    assert links.view(home.db, home.user)["catching_up"] is True
    home.sync(2)
    assert [row.name for row in home.db.query(PostLabel).filter_by(user_id=home.user.id)] == ["News"]
    assert links.view(home.db, home.user)["catching_up"] is False


def test_a_retry_the_cloud_drops_out_of_is_made_again(home):
    home.cloud.refuses["a.png"] = ("media_library_full", "Your media library is full.")
    _save(home)
    home.sync()
    home.cloud.refuses.clear()

    def put_off():
        return home.db.query(SyncAlias).filter_by(user_id=home.user.id, kind="media").populate_existing().one()

    put_off().retry_at = datetime.now(timezone.utc)
    home.db.commit()
    send, home.cloud.send_file = home.cloud.send_file, _gone
    home.sync()
    home.cloud.send_file = send
    assert home.link().error_code == "cloud_unreachable" and put_off().retry_at is not None
    put_off().retry_at = datetime.now(timezone.utc)
    home.db.commit()
    home.sync()
    assert put_off().remote_id is not None and put_off().retry_at is None and put_off().error_code is None


def _gone(*a, **k):
    from app.services.cloud_link.client import Unreachable

    raise Unreachable("http 502")


def test_a_post_that_failed_here_does_not_go_out_there_at_its_old_time(home):
    post, row = home.schedule(home.cloud.main, at=soon(1500))
    home.sync()
    home.cloud.down = True
    home.db.execute(text("UPDATE scheduled_posts SET scheduled_at = :t WHERE id = :i"), {"t": soon(-40), "i": str(row.id)})
    home.db.commit()
    home.sync()
    assert home.get(ScheduledPost, row.id).status == "failed"
    home.cloud.down = False
    home.sync(2)
    assert home.cloud.docs[("post", str(post.id))]["deliveries"] == []
    failed = home.get(ScheduledPost, row.id)
    assert (failed.status, failed.failure_code) == ("failed", "cloud_unreachable"), "and it still says why here"


def test_publish_now_goes_between_the_parts_of_a_long_file(home, monkeypatch):
    _save(home, name="long.png")
    made = {}
    send = home.cloud.send_file

    def pressed_meanwhile(about, body, between):
        if not made:
            with second_session() as other:
                user = other.get(User, home.user.id)
                post = make_post(other, user, content="now", social_connection_id=uuid.UUID(home.cloud.main))
                task = make_publish_task(other, user, post=post, connection=home.connection(home.cloud.main),
                                         platform="threads", status="publishing", celery_task_id=uuid.uuid4().hex)
                other.commit()
                made.update(post=str(post.id), task=str(task.id))
            between()
            made["asked"] = [ask for change in home.pushes() for ask in change["deliveries"]["set"]]
        return send(about, body)

    monkeypatch.setattr(home.cloud, "send_file", pressed_meanwhile)
    home.sync()
    assert [ask["id"] for ask in made["asked"]] == [made["task"]]
    assert made["asked"][0]["now"] is True and made["asked"][0]["since"] < made["asked"][0]["at"]


def test_a_new_key_tells_the_cloud_which_one_it_replaces(home):
    links.connect(home.db, home.user, "pst_other")
    assert home.cloud.hellos[-1]["was"] == "pst_key"
    links.connect(home.db, home.user, "pst_other")
    assert "was" not in home.cloud.hellos[-1]


def test_an_approved_copy_names_its_cover_by_the_clouds_id(home):
    cover = home.cloud.file(PNG, "cover.png")
    home.sync()
    mine = str(home.db.query(SyncAlias).filter_by(user_id=home.user.id, kind="media").one().local_id)
    assert mine != cover
    post, row = home.schedule(home.cloud.main)
    row.resolved_parts = [{"text": "hello", "media_ids": [], "network_settings": {"thumbnail_media_id": mine, "privacy": "public"}}]
    row.confirmed_settings, row.parts_confirmed_at = {}, datetime.now(timezone.utc)
    home.db.commit()
    home.sync()
    ask = home.pushes()[-1]["deliveries"]["set"][0]
    assert ask["confirmed"]["parts"][0]["network_settings"] == {"thumbnail_media_id": cover, "privacy": "public"}
    assert home.get(ScheduledPost, row.id).resolved_parts[0]["network_settings"]["thumbnail_media_id"] == mine
