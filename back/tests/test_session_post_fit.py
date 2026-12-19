"""A post written with no account, then given a free X account.

A thread drafted with no account picked carried the 500 default, so a 644-character
part was saved; picking a free X account (280 per post) left it standing and X
refused it at publish. ``POST /sessions/{id}/posts/{pid}/fit`` splits every part over
the account's limit where it breaks, every word kept: state and the shadow post get
the same parts, each part's first piece keeps its segment and media, History keeps
the old version.
"""

from __future__ import annotations

import uuid

import pytest

from app.services.post_length import post_length, x_weighted_length
from app.services.sessions.part_split import split_to_fit
from app.services.sessions.post_fit import fitted_part_inputs
from tests.factories import (
    make_bluesky_connection,
    make_linkedin_connection,
    make_post,
    make_post_media,
    make_post_segment,
    make_x_connection,
)
from tests.factories.adk_sessions import (  # noqa: F401  (fixture import)
    fake_adk,
    make_session_post,
    make_session_state,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

SENTENCE = "Every plugin here saves me a few minutes a day, and together they add up to hours."
LONG = " ".join([SENTENCE] * 8)  # 663 characters


def _words(texts: list[str]) -> list[str]:
    return " ".join(texts).split()


# --------------------------------------------------------------------------- #
# The split itself
# --------------------------------------------------------------------------- #
def test_only_parts_over_the_cap_split_and_the_first_piece_keeps_id_and_media():
    seg, media = uuid.uuid4(), uuid.uuid4()
    parts = fitted_part_inputs(["Short hook.", LONG], 280, "x", [None, seg], {seg: [media]})

    assert parts[0].content == "Short hook." and parts[0].id is None
    assert parts[1].id == seg and parts[1].media_ids == [media]
    assert all(p.id is None and p.media_ids == [] for p in parts[2:])
    assert all(x_weighted_length(p.content) <= 280 for p in parts)
    assert _words([p.content for p in parts]) == _words(["Short hook.", LONG])


def test_split_counts_the_way_x_counts():
    """X weighs a link 23 whatever its length: a long URL does not force a split."""
    url = "https://example.com/" + "a" * 300
    assert split_to_fit([f"See {url} now"], 280, "x") == [f"See {url} now"]


def test_more_than_the_thread_maximum_is_refused():
    from app.services.sessions.errors import PartsTooManyToFit

    with pytest.raises(PartsTooManyToFit):
        fitted_part_inputs(["z" * 280 * 26], 280, "x", [None], {})


# --------------------------------------------------------------------------- #
# POST /{session_id}/posts/{post_id}/fit
# --------------------------------------------------------------------------- #
def _shadow_thread(db, user, parts):
    shadow = make_post(db, user, content=parts[0], status="session_shadow", is_thread=len(parts) > 1)
    segments = [make_post_segment(db, shadow, content=text, position=i) for i, text in enumerate(parts[1:], 1)]
    db.commit()
    return shadow, segments


def _seed(fake_adk, user, post):
    return fake_adk.seed(user.id, state=make_session_state(posts=[post], selected_post_id=post["id"]))


@pytest.mark.integration
def test_free_x_account_splits_the_long_part_in_state_and_shadow(
    client, db, fake_adk, user, as_user, fake_redis
):
    conn = make_x_connection(db, user, verified_type=None)
    texts = ["Ten plugins I use every day.", LONG, "Which one would you add?"]
    shadow, segments = _shadow_thread(db, user, texts)
    image = make_post_media(db, shadow, position=0, segment_id=segments[0].id)
    db.commit()
    post = make_session_post(post=texts[0], parts=texts, is_thread=True, db_post_id=str(shadow.id))
    sid = _seed(fake_adk, user, post)

    resp = client.post(f"/api/sessions/{sid}/posts/{post['id']}/fit",
                       json={"social_connection_id": str(conn.id)}, headers=as_user)
    assert resp.status_code == 200, resp.text

    state = fake_adk.raw_state(user.id, sid)
    saved = state["posts"][0]["parts"]
    assert len(saved) > 3
    assert all(post_length("x", text) <= 280 for text in saved)
    assert _words(saved) == _words(texts)
    assert saved[0] == texts[0] and saved[-1] == texts[-1]
    assert [a["parts"] for a in state["archived_posts"]] == [texts]

    db.refresh(shadow)
    shadow_parts = [shadow.content, *(s.content for s in sorted(shadow.segments, key=lambda s: s.position))]
    assert shadow_parts == saved
    db.refresh(image)
    assert image.segment_id == segments[0].id  # the long part's first piece keeps its image
    assert [p["parts"] for p in resp.json()["posts"]] == [saved]


@pytest.mark.integration
def test_premium_x_account_or_a_fitting_post_is_left_as_is(
    client, db, fake_adk, user, as_user, fake_redis
):
    premium = make_x_connection(db, user, verified_type="blue")
    bluesky = make_bluesky_connection(db, user)
    texts = ["Hook.", LONG]
    post = make_session_post(post=texts[0], parts=texts, is_thread=True)
    sid = _seed(fake_adk, user, post)
    url = f"/api/sessions/{sid}/posts/{post['id']}/fit"

    assert client.post(url, json={"social_connection_id": str(premium.id)}, headers=as_user).status_code == 200
    state = fake_adk.raw_state(user.id, sid)
    assert state["posts"][0]["parts"] == texts and state["archived_posts"] == []

    # Bluesky publishes 300 per post: the same thread is split there.
    assert client.post(url, json={"social_connection_id": str(bluesky.id)}, headers=as_user).status_code == 200
    assert all(len(t) <= 300 for t in fake_adk.raw_state(user.id, sid)["posts"][0]["parts"])


@pytest.mark.integration
def test_a_single_post_over_the_cap_becomes_a_thread(client, db, fake_adk, user, as_user, fake_redis):
    conn = make_x_connection(db, user, verified_type=None)
    post = make_session_post(post=LONG)
    sid = _seed(fake_adk, user, post)

    resp = client.post(f"/api/sessions/{sid}/posts/{post['id']}/fit",
                       json={"social_connection_id": str(conn.id)}, headers=as_user)
    assert resp.status_code == 200, resp.text
    saved = fake_adk.raw_state(user.id, sid)["posts"][0]
    assert saved["is_thread"] is True and _words(saved["parts"]) == _words([LONG])


@pytest.mark.integration
def test_a_single_post_with_a_stale_one_part_list_fits_from_its_text(client, db, fake_adk, user, as_user, fake_redis):
    """After an undo the post kept a one-part list with its old short text; a hand edit
    made it 663 characters. The edit drops that list, and Fit splits the text."""
    conn = make_x_connection(db, user, verified_type=None)
    post = make_session_post(post="Old short text.", parts=["Old short text."])
    sid = _seed(fake_adk, user, post)

    edit = client.put(f"/api/sessions/{sid}/posts/{post['id']}", json={"post": LONG}, headers=as_user)
    assert edit.status_code == 200, edit.text
    assert fake_adk.raw_state(user.id, sid)["posts"][0]["parts"] is None

    # A list still stale from before the fix: the text decides it.
    state = fake_adk.raw_state(user.id, sid)
    state["posts"][0]["parts"] = ["Old short text."]
    resp = client.post(f"/api/sessions/{sid}/posts/{post['id']}/fit",
                       json={"social_connection_id": str(conn.id)}, headers=as_user)
    assert resp.status_code == 200, resp.text
    saved = fake_adk.raw_state(user.id, sid)["posts"][0]
    assert saved["is_thread"] is True and _words(saved["parts"]) == _words([LONG])
    assert all(post_length("x", text) <= 280 for text in saved["parts"])


@pytest.mark.integration
def test_refusals_name_their_reason(client, db, fake_adk, user, second_user, as_user, fake_redis):
    foreign = make_x_connection(db, second_user)
    linkedin = make_linkedin_connection(db, user)
    post = make_session_post(post=LONG)
    sid = _seed(fake_adk, user, post)
    url = f"/api/sessions/{sid}/posts/{post['id']}/fit"

    foreign_resp = client.post(url, json={"social_connection_id": str(foreign.id)}, headers=as_user)
    assert (foreign_resp.status_code, foreign_resp.json()["detail"]) == (404, "Account not found")
    linkedin_resp = client.post(url, json={"social_connection_id": str(linkedin.id)}, headers=as_user)
    assert linkedin_resp.status_code == 400
    assert linkedin_resp.json()["detail"] == "LinkedIn does not support multipart posts"
    missing = client.post(f"/api/sessions/{sid}/posts/nope/fit",
                          json={"social_connection_id": str(linkedin.id)}, headers=as_user)
    assert (missing.status_code, missing.json()["detail"]) == (404, "Post not found")
    assert fake_adk.raw_state(user.id, sid)["posts"][0]["post"] == LONG


# --------------------------------------------------------------------------- #
# a post for several accounts — the account's own version, nothing else moves
# --------------------------------------------------------------------------- #
def _multi(main, *extras, post=LONG, **kw):
    return make_session_post(post=post, social_connection_id=str(main.id), accounts_set=True, per_connection_settings={
        str(c.id): {"target": True, **kw.get(str(c.id), {})} for c in extras})


def _fit(client, as_user, sid, post, conn):
    return client.post(f"/api/sessions/{sid}/posts/{post['id']}/fit",
                       json={"social_connection_id": str(conn.id)}, headers=as_user)


@pytest.mark.integration
def test_an_extra_account_of_a_main_with_no_threads_gets_its_own_split(client, db, fake_adk, user, as_user, fake_redis):
    linkedin, x = make_linkedin_connection(db, user), make_x_connection(db, user, verified_type=None)
    post = _multi(linkedin, x)
    sid = _seed(fake_adk, user, post)

    resp = _fit(client, as_user, sid, post, x)
    assert resp.status_code == 200, resp.text

    state = fake_adk.raw_state(user.id, sid)
    saved = state["posts"][0]
    assert saved["post"] == LONG and not saved.get("parts") and not saved.get("is_thread")
    parts = saved["per_connection_settings"][str(x.id)]["parts_override"]
    assert len(parts) > 1 and _words(parts) == _words([LONG]) and all(post_length("x", p) <= 280 for p in parts)
    assert str(linkedin.id) not in saved["per_connection_settings"]
    assert "own_versions" not in saved  # code's split, not the user's own text: it follows later edits
    [old] = state["archived_posts"]  # History and undo hold the post as it was
    assert old["post"] == LONG and "parts_override" not in old["per_connection_settings"][str(x.id)]
    assert resp.json()["posts"][0]["per_connection_settings"][str(x.id)]["parts_override"] == parts
    # Again: it fits already, nothing written.
    assert _fit(client, as_user, sid, post, x).status_code == 200
    assert len(fake_adk.raw_state(user.id, sid)["archived_posts"]) == 1


@pytest.mark.integration
def test_of_two_threading_accounts_each_is_split_alone(client, db, fake_adk, user, as_user, fake_redis):
    """X's tab never chops the Threads text, whichever of the two is the main account."""
    bluesky, x = make_bluesky_connection(db, user), make_x_connection(db, user, verified_type=None)
    post = _multi(x, bluesky)
    sid = _seed(fake_adk, user, post)

    assert _fit(client, as_user, sid, post, x).status_code == 200  # the main account's own
    saved = fake_adk.raw_state(user.id, sid)["posts"][0]
    x_parts = saved["per_connection_settings"][str(x.id)]["parts_override"]
    assert saved["post"] == LONG and not saved.get("parts") and all(post_length("x", p) <= 280 for p in x_parts)
    assert "parts_override" not in saved["per_connection_settings"][str(bluesky.id)]

    assert _fit(client, as_user, sid, post, bluesky).status_code == 200  # then the other's
    saved = fake_adk.raw_state(user.id, sid)["posts"][0]
    assert saved["post"] == LONG and saved["per_connection_settings"][str(x.id)]["parts_override"] == x_parts
    assert all(len(p) <= 300 for p in saved["per_connection_settings"][str(bluesky.id)]["parts_override"])
    assert not saved.get("own_versions")


@pytest.mark.integration
def test_a_shared_thread_stays_as_it_is_under_an_extra_accounts_split(client, db, fake_adk, user, as_user, fake_redis):
    linkedin, x = make_linkedin_connection(db, user), make_x_connection(db, user, verified_type=None)
    texts = ["Hook.", LONG]
    post = {**_multi(linkedin, x, post="Hook."), "parts": texts, "is_thread": True}
    sid = _seed(fake_adk, user, post)

    assert _fit(client, as_user, sid, post, x).status_code == 200
    saved = fake_adk.raw_state(user.id, sid)["posts"][0]
    assert saved["parts"] == texts
    assert _words(saved["per_connection_settings"][str(x.id)]["parts_override"]) == _words(texts)


@pytest.mark.integration
def test_a_version_already_sent_is_refused(client, db, fake_adk, user, as_user, fake_redis, monkeypatch):
    linkedin, x = make_linkedin_connection(db, user), make_x_connection(db, user, verified_type=None)
    post = _multi(linkedin, x)
    sid = _seed(fake_adk, user, post)
    monkeypatch.setattr("app.services.sessions.card_edit.card_sent_accounts", lambda *a: {str(x.id): "published"})

    resp = _fit(client, as_user, sid, post, x)
    assert resp.status_code == 409 and "already got its post" in resp.json()["detail"]
    assert "parts_override" not in fake_adk.raw_state(user.id, sid)["posts"][0]["per_connection_settings"][str(x.id)]


@pytest.mark.integration
def test_a_typed_version_split_again_stays_the_users_own(client, db, fake_adk, user, as_user, fake_redis):
    linkedin, x = make_linkedin_connection(db, user), make_x_connection(db, user, verified_type=None)
    typed = " ".join(["Their own words for X, every one of them typed here."] * 8)
    post = _multi(linkedin, x, **{str(x.id): {"content_override": typed}})
    sid = _seed(fake_adk, user, post)

    assert _fit(client, as_user, sid, post, x).status_code == 200
    saved = fake_adk.raw_state(user.id, sid)["posts"][0]
    assert _words(saved["per_connection_settings"][str(x.id)]["parts_override"]) == _words([typed])
    assert saved["own_versions"] == [str(x.id)]
