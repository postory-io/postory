"""A copy whose AI goes through Postory Cloud: the cloud charges each picture or video, so the copy's receipt names
that charge — it said nothing while the cloud took 2 credits. The cloud's answer names what it charged as
its cost (in dollars, 100 credits each); the copy never works it out. No ledger row is written on the copy."""
import importlib.util
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.config import settings
from app.edition import CORE_DIR
from app.services import ai_access
from app.services.images import jobs
from app.services.images import models as image_models
from app.services.images.models import DEFAULT_MODEL, credits_for
from app.services.videos import models as video_models
from app.services.videos import pipeline
from tests.factories import make_user

_spec = importlib.util.spec_from_file_location("core_ai_prices_receipt", CORE_DIR / "services/ai_prices.py")
core = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(core)


@pytest.fixture()
def linked(monkeypatch):
    held = {"token": "t", "url": "https://cloud.example/api/copy/ai", "expires_at": 9e12, "prices": {}}
    monkeypatch.setattr(ai_access, "_pass", lambda: held)
    monkeypatch.setattr(settings, "openrouter_api_key", "")
    for module in (image_models, video_models):
        monkeypatch.setattr(module, "ai_prices", core)


def test_a_linked_copys_picture_receipt_names_the_clouds_charge(db, monkeypatch, linked):
    user = make_user(db)
    monkeypatch.setattr(jobs, "CLOUD", False)
    row = SimpleNamespace(model=DEFAULT_MODEL, user_id=user.id, price_credits=Decimal(3))
    assert jobs._charge(db, row, Decimal("0.02")) == credits_for(Decimal("0.02"), Decimal(3)) == Decimal(2)


def test_a_picture_with_no_price_here_names_no_charge(db, monkeypatch):
    user = make_user(db)
    monkeypatch.setattr(jobs, "CLOUD", False)
    row = SimpleNamespace(model=DEFAULT_MODEL, user_id=user.id, price_credits=Decimal(0))
    assert jobs._charge(db, row, Decimal("0.0133")) == 0


def test_a_linked_copys_video_receipt_names_the_clouds_charge(db, monkeypatch, linked):
    user = make_user(db)
    monkeypatch.setattr(pipeline, "CLOUD", False)
    row = SimpleNamespace(model="x-ai/grok-imagine-video", user_id=user.id, price_credits=Decimal(9), id=None,
                          duration_s=3, resolution="480p", target="chat")
    assert pipeline._charge(db, row, Decimal("0.08")) == Decimal(8)
    assert pipeline._charge(db, row, Decimal("0.5")) == Decimal(9)  # never past the price shown
