"""A library file's AI model and its full preview record; the backfill link.

``image_generations.asset_id`` names the gallery file a generation made, on every path: the
list carries the model (``ai``), ``GET /api/media-library/{id}`` the model, the prompt, the
folder and every post. A backfill links older generations by their chat
photo's and post media's structured traces.
"""

from __future__ import annotations

import importlib.util
import uuid
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.models.chat_attachment import ChatAttachment
from app.models.image_generation import ImageGeneration
from app.models.media_asset import MediaAsset
from app.models.media_folder import MediaFolder
from app.models.post_media import PostMedia
from app.services.images.models import IMAGE_MODELS
from app.services.media_library_list import POSTS_PER_FILE
from tests.factories import make_post, make_x_connection
from tests.integration.api.test_media_library_filters import T0, _asset, _on

pytestmark = pytest.mark.integration
LIBRARY = "/api/media-library"
MODEL = next(iter(IMAGE_MODELS.values()))


def _generation(db, user, *, asset=None, model=MODEL.id, prompt="A red bicycle", **where):
    row = ImageGeneration(
        id=uuid.uuid4(), user_id=user.id, prompt=prompt, model=model, aspect="1:1", status="succeeded",
        price_credits=Decimal("6"), idempotency_key=uuid.uuid4(), asset_id=asset.id if asset else None, **where,
    )
    db.add(row)
    db.flush()
    return row


def test_the_list_names_each_ai_files_model(client, db, user, as_user):
    made = _asset(db, user, "made.jpg", source="ai")
    retired = _asset(db, user, "retired.jpg", minutes=1, source="ai")
    plain = _asset(db, user, "plain.jpg", minutes=2)
    _generation(db, user, asset=made)
    _generation(db, user, asset=retired, model="old/model-1")
    db.commit()
    items = {i["file_name"]: i for i in client.get(LIBRARY, headers=as_user).json()["items"]}
    assert items["made.jpg"]["ai"] == {"model_id": MODEL.id, "model_name": MODEL.label}
    assert items["retired.jpg"]["ai"] == {"model_id": "old/model-1", "model_name": "old/model-1"}
    assert items[plain.file_name]["ai"] is None


def test_the_detail_carries_every_post_the_folder_and_the_prompt(client, db, user, as_user):
    account = make_x_connection(db, user)
    folder = MediaFolder(id=uuid.uuid4(), user_id=user.id, name="Kiln")
    db.add(folder)
    db.flush()
    asset = _asset(db, user, "made.jpg", source="ai")
    asset.folder_id = folder.id
    posts = [make_post(db, user, social_connection_id=account.id, content=f"Post {n}") for n in range(POSTS_PER_FILE + 2)]
    for post in posts:
        _on(db, post, asset)
    _generation(db, user, asset=asset, prompt="A red bicycle on a blue wall")
    db.commit()

    resp = client.get(f"{LIBRARY}/{asset.id}", headers=as_user)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["used_in_posts"] == POSTS_PER_FILE + 2
    assert sorted(p["id"] for p in body["posts"]) == sorted(str(p.id) for p in posts)  # not capped at 10
    assert body["posts"][0]["accounts"][0]["id"] == str(account.id)
    assert body["folder"] == {"id": str(folder.id), "name": "Kiln"}
    assert body["ai"]["model_name"] == MODEL.label and body["ai"]["prompt"] == "A red bicycle on a blue wall"
    assert body["source"] == "ai" and body["file_name"] == "made.jpg"
    # The list still carries 10.
    item = next(i for i in client.get(LIBRARY, headers=as_user).json()["items"] if i["id"] == str(asset.id))
    assert len(item["posts"]) == POSTS_PER_FILE and set(item["ai"]) == {"model_id", "model_name"}


def test_a_plain_file_in_general_and_another_users_file(client, db, user, second_user, as_user):
    plain = _asset(db, user, "plain.jpg")
    theirs = _asset(db, second_user, "theirs.jpg")
    gone = _asset(db, user, "gone.jpg")
    gone.deleted_at = T0
    db.commit()
    body = client.get(f"{LIBRARY}/{plain.id}", headers=as_user).json()
    assert (body["folder"], body["ai"], body["posts"], body["used_in_posts"]) == (None, None, [], 0)
    for missing in (theirs.id, gone.id, uuid.uuid4()):
        assert client.get(f"{LIBRARY}/{missing}", headers=as_user).status_code == 404


def _medialib11(db):
    path = next(Path(__file__).resolve().parents[3].glob("alembic/versions/*_medialib11_*.py"))
    spec = importlib.util.spec_from_file_location("medialib11", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    migration.op = SimpleNamespace(execute=lambda sql: db.execute(text(sql)))
    return migration


