"""Legacy STUB rows: what the legacy copy holds, and what an import does with them.

The legacy copy put the X voice embeddings into ``x_imported_posts`` as rows with text
and nothing else — no metrics, no permalink, no media, no import
run. An import once counted them as already known and sent
``ON CONFLICT DO NOTHING``, so a run "saw" 212 posts and filled in none. Pinned
here (``x_data/placeholders.py``):

* a stub is not a known id, and the provider UPGRADES it in place — counted as
  ``upgraded``, never billed as ``new``, this run's
  ``import_run_id`` stamped;
* an upgraded row is no longer a stub, so the next import leaves it alone.
"""

from __future__ import annotations

import pytest

from app.models.x_import import XImportedPost, XImportRun
from app.services.x_data import ingest
from app.services.x_data.placeholders import is_stub
from tests.factories import make_user, make_x_connection
from tests.support.x_data_walk import EMBED_DIM, tweet

pytestmark = pytest.mark.db

SNOWFLAKE = "1700000000000000001"


@pytest.fixture()
def stubbed(db, monkeypatch):
    user = make_user(db)
    connection = make_x_connection(
        db, user, platform_user_id="111222333", platform_username="me_user"
    )
    stub = XImportedPost(
        user_id=user.id,
        social_connection_id=connection.id,
        platform_post_id=SNOWFLAKE,
        text="the first 280 characters, cut",
        media_type="TEXT",
    )
    db.add(stub)
    db.commit()
    embedded: list[list[str]] = []

    async def fake_embed(texts):
        embedded.append(list(texts))
        return [[0.1] * EMBED_DIM for _ in texts]

    # Ingest embeds nothing; a call here would be a regression.
    from app.services import post_embeddings

    monkeypatch.setattr(post_embeddings, "_aembed", fake_embed)
    return connection, stub, embedded


def _run(db, connection) -> XImportRun:
    run = XImportRun(
        user_id=connection.user_id, social_connection_id=connection.id,
        status="running", kind="import", requested_posts=1, requested_replies=0,
        result_json={"streams": ["posts"]},
    )
    db.add(run)
    db.commit()
    return run


async def test_a_stub_is_upgraded_in_place_and_never_billed(db, stubbed):
    connection, stub, embedded = stubbed
    assert is_stub(stub)
    assert SNOWFLAKE not in ingest.existing_ids(db, connection.id, "posts")
    run = _run(db, connection)

    counts = await ingest.ingest_items(
        db, connection, stream="posts", run_id=run.id,
        items=[tweet(SNOWFLAKE, text="the whole post, not cut", likes=7, views=900)],
    )

    assert (counts.new, counts.seen, counts.upgraded) == (0, 1, 1)
    db.refresh(stub)
    assert (stub.likes, stub.views) == (7, 900)
    assert stub.text == "the whole post, not cut"
    assert stub.permalink == f"https://x.com/i/web/status/{SNOWFLAKE}"
    assert stub.import_run_id == run.id
    assert embedded == [], "ingest embeds nothing"
    assert not is_stub(stub)
    assert db.query(XImportedPost).count() == 1, "upgraded, not duplicated"


async def test_an_upgraded_stub_is_known_and_left_alone_next_time(db, stubbed):
    connection, stub, _embedded = stubbed
    await ingest.ingest_items(
        db, connection, stream="posts", items=[tweet(SNOWFLAKE, likes=7)],
    )
    assert SNOWFLAKE in ingest.existing_ids(db, connection.id, "posts")

    again = await ingest.ingest_items(
        db, connection, stream="posts", items=[tweet(SNOWFLAKE, likes=99)],
    )
    assert (again.new, again.upgraded) == (0, 0)
    # Through the back door too: the statement's WHERE is what refuses.
    counts = ingest._insert_batch(
        db, connection, stream="posts",
        batch=ingest._rows_for("posts", [tweet(SNOWFLAKE, likes=99)], connection),
        run_id=None, rewrite=False,
    )
    assert (counts.new, counts.upgraded) == (0, 0)
    db.refresh(stub)
    assert stub.likes == 7


async def test_a_stub_is_upgraded_by_an_item_without_a_permalink(db, stubbed):
    connection, stub, _embedded = stubbed
    item = tweet(SNOWFLAKE, likes=3)
    item.pop("permalink")  # a parser that ever omits it still ends the stub

    counts = await ingest.ingest_items(db, connection, stream="posts", items=[item])

    assert (counts.new, counts.upgraded) == (0, 1)
    db.refresh(stub)
    assert stub.likes == 3 and not is_stub(stub)
