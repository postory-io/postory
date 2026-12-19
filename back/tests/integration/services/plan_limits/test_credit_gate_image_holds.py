"""The credit gate of a chat turn (and every other caller of
``check_credit_limit``: Edit with AI, customize, feeds) holds
back what the user's open AI image generations may still take
(``images.jobs.held_credits``), as ``publish_credits_available`` does. Without
it a turn started on credits an image had reserved, and once the image was
charged the ledger went negative.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from app.models.image_generation import ImageGeneration
from app.services.plan_limits import LimitExceeded, check_credit_limit
from tests.factories import make_credit_purchase, make_user


def _image_hold(db, user, credits: float) -> None:
    db.add(ImageGeneration(
        user_id=user.id, prompt="a cup", model="test-model", aspect="1:1",
        status="queued", price_credits=Decimal(str(credits)), idempotency_key=uuid.uuid4(),
    ))
    db.commit()


def _funded(db, credits: float):
    user = make_user(db)
    make_credit_purchase(db, user, credits=credits)
    return user


def test_what_the_image_leaves_still_starts_a_turn(db):
    user = _funded(db, 30)
    _image_hold(db, user, 20)
    check_credit_limit(db, user)
