"""An account on a network that posts one part, with no version of its own, goes out with
part 1 of a shared thread and only part 1's media — the one resolver (``post_variants.effective_post_parts``)
every reader goes through: the delivery plan, the content gates, the calendar card, the MCP/API accounts.

The
rule: where multi-part is available it goes out in parts, where not, part 1 alone.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services.post_delivery_validation import collect_part_issues
from app.services.post_plan import KIND_THREAD, REPLY_ROOT, delivery_texts, effective_delivery_plan
from app.services.post_variants import effective_post_content, effective_post_parts, part_one_only
from app.services.posts.capabilities import check_multipart_targets
from app.services.threads_util import get_effective_parts_media
from tests.factories import make_connection, make_post, make_post_media, make_post_segment, make_user, make_x_connection

pytestmark = pytest.mark.db


@pytest.fixture()
def mixed(db):
    """A 3-part thread for X (main), Facebook, LinkedIn, YouTube and TikTok, each part with its own image."""
    user = make_user(db)
    x = make_x_connection(db, user, platform_username="owner")
    others = {p: make_connection(db, user, platform=p, platform_username=f"{p}-acct")
              for p in ("facebook", "linkedin", "youtube", "tiktok")}
    post = make_post(db, user, content="Part one.", social_connection_id=x.id, is_thread=True,
                     per_connection_settings={str(c.id): {"target": True} for c in others.values()})
    segments = [make_post_segment(db, post, position=n, content=f"Part {n + 1}.") for n in (1, 2)]
    media = [make_post_media(db, post, position=0)]
    media += [make_post_media(db, post, position=0, segment_id=s.id) for s in segments]
    db.flush()
    db.refresh(post)
    return SimpleNamespace(user=user, x=x, post=post, media=media, **others)


def test_each_network_gets_its_parts_comments_or_part_one(db, mixed):
    post = mixed.post
    x_plan = effective_delivery_plan(db, post, mixed.x)
    assert [p.text for p in x_plan] == ["Part one.", "Part 2.", "Part 3."]
    assert [list(p.media_ids) for p in x_plan] == [[m.id] for m in mixed.media]

    fb_plan = effective_delivery_plan(db, post, mixed.facebook)
    assert [p.text for p in fb_plan] == ["Part one.", "Part 2.", "Part 3."]
    assert [p.reply_to for p in fb_plan[1:]] == [REPLY_ROOT, REPLY_ROOT]  # comments under part 1

    for conn in (mixed.linkedin, mixed.youtube, mixed.tiktok):
        plan = effective_delivery_plan(db, post, conn)
        assert [(p.text, list(p.media_ids), p.kind) for p in plan] == [("Part one.", [mixed.media[0].id], KIND_THREAD)]
        assert part_one_only(post, conn)
        assert effective_post_content(post, conn) == "Part one."


def test_the_gates_take_part_one_on_a_one_part_network(db, mixed):
    """No ``multipart_unsupported`` for an inheriting LinkedIn account: it was the block set."""
    issues = collect_part_issues(mixed.post, mixed.linkedin, delivery_texts(db, mixed.post, mixed.linkedin))
    assert "multipart_unsupported" not in [i.code for i in issues]
    check_multipart_targets(db, mixed.post, mixed.user.id, 3)  # saves


def test_an_id_resolves_through_the_posts_session(db, mixed):
    """A reader holding only the account's id (the publisher's options, pacing) gets the same answer."""
    assert effective_post_parts(mixed.post, mixed.linkedin.id) == ["Part one."]
    assert effective_post_parts(mixed.post, str(mixed.x.id)) == ["Part one.", "Part 2.", "Part 3."]
    texts = [t for t, _m in get_effective_parts_media(db, mixed.post, mixed.youtube.id)]
    assert texts == ["Part one."]


def test_part_one_over_the_networks_limit_is_an_issue_never_a_cut(db, mixed):
    post = mixed.post
    post.content = "word " * 700  # 3,500 characters: over LinkedIn's 3,000
    db.flush()
    parts = effective_post_parts(post, mixed.linkedin)
    assert parts == [post.content]
    codes = [i.code for i in collect_part_issues(post, mixed.linkedin, parts)]
    assert codes and "multipart_unsupported" not in codes


def test_an_own_version_wins_and_an_own_thread_on_a_one_part_network_is_refused(db, mixed):
    from app.services.coded_http_error import CodedHTTPException

    post = mixed.post
    li = str(mixed.linkedin.id)
    post.per_connection_settings = {**post.per_connection_settings,
                                    li: {"target": True, "parts_override": ["The whole thread, one post."]}}
    db.flush()
    assert effective_post_parts(post, mixed.linkedin) == ["The whole thread, one post."]
    assert not part_one_only(post, mixed.linkedin)

    post.per_connection_settings = {**post.per_connection_settings, li: {"target": True, "parts_override": ["a", "b"]}}
    db.flush()
    assert effective_post_parts(post, mixed.linkedin) == ["a", "b"]
    assert "multipart_unsupported" in [i.code for i in collect_part_issues(post, mixed.linkedin, ["a", "b"])]
    with pytest.raises(CodedHTTPException) as refused:
        check_multipart_targets(db, post, mixed.user.id, 3)
    assert refused.value.fields["network"] == "linkedin"


def test_a_thread_for_one_part_networks_alone_is_still_refused(db):
    """Parts 2..N with no account to take them can never go out: a LinkedIn-only thread stays refused."""
    from app.services.coded_http_error import CodedHTTPException

    user = make_user(db)
    li = make_connection(db, user, platform="linkedin")
    post = make_post(db, user, content="one", social_connection_id=li.id, is_thread=True)
    make_post_segment(db, post, position=1, content="two")
    db.flush()
    db.refresh(post)
    with pytest.raises(CodedHTTPException):
        check_multipart_targets(db, post, user.id, 2)


def test_a_single_post_and_a_detached_stand_in_are_unchanged(db, mixed):
    single = make_post(db, mixed.user, content="Only.", social_connection_id=mixed.x.id)
    assert effective_post_parts(single, mixed.linkedin) == ["Only."]
    stand_in = SimpleNamespace(content="a", segments=[SimpleNamespace(content="b", position=1)],
                               per_connection_settings={})
    assert effective_post_parts(stand_in, "some-id") == ["a", "b"]  # its platform unknown: nothing dropped
    assert effective_post_parts(stand_in, "some-id", platform="linkedin") == ["a"]
    assert effective_post_parts(stand_in, SimpleNamespace(id="i", platform="threads")) == ["a", "b"]
