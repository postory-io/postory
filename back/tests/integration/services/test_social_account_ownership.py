"""One provider account may have only one Postory owner."""

import uuid

import pytest
from fastapi import HTTPException

from app.services.social_account_ownership import (
    claim_social_account,
    sync_social_account_ownership_exemption,
)
from tests.factories import make_user, make_x_connection


def _normal_user(db, **overrides):
    values = {"is_test_user": False, **overrides}
    return make_user(
        db,
        email=f"customer-{uuid.uuid4().hex}@example.com",
        **values,
    )


def test_same_user_can_reconnect_the_existing_provider_account(db):
    owner = _normal_user(db)
    connection = make_x_connection(db, owner, platform_user_id="provider-123")

    claimed, exempt = claim_social_account(
        db,
        user_id=owner.id,
        platform="x",
        platform_user_id="provider-123",
    )

    assert claimed.id == connection.id
    assert exempt is False


def test_another_user_gets_structured_conflict_with_only_a_masked_hint(db):
    owner = _normal_user(db)
    owner_email = owner.email
    other = _normal_user(db)
    make_x_connection(db, owner, platform_user_id="provider-123")

    with pytest.raises(HTTPException) as caught:
        claim_social_account(
            db,
            user_id=other.id,
            platform="x",
            platform_user_id="provider-123",
        )

    assert caught.value.status_code == 409
    assert caught.value.detail == {
        "code": "social_account_already_connected",
        "platform": "x",
        "message": "This social account is already connected to Postory.",
        # How the owner signs in, masked; never the id or the address.
        "owner_hint": {"method": "email", "email_masked": "c\u2022\u2022\u2022@example.com"},
    }
    assert str(owner_email) not in str(caught.value.detail)
    assert str(owner.id) not in str(caught.value.detail)


def test_provider_ids_are_scoped_by_platform(db):
    owner = _normal_user(db)
    other = _normal_user(db)
    make_x_connection(db, owner, platform_user_id="shared-numeric-id")

    claimed, exempt = claim_social_account(
        db,
        user_id=other.id,
        platform="threads",
        platform_user_id="shared-numeric-id",
    )

    assert claimed is None
    assert exempt is False


def test_normal_user_ignores_test_connection_when_claiming_ownership(db):
    test_owner = make_user(db, is_test_user=True)
    normal_user = _normal_user(db)
    make_x_connection(
        db,
        test_owner,
        platform_user_id="provider-123",
        ownership_exempt=True,
    )

    claimed, exempt = claim_social_account(
        db,
        user_id=normal_user.id,
        platform="x",
        platform_user_id="provider-123",
    )

    assert claimed is None
    assert exempt is False


def test_removing_exemption_is_blocked_when_normal_owner_exists(db):
    normal_owner = _normal_user(db)
    test_user = _normal_user(db, is_test_user=True)
    make_x_connection(db, normal_owner, platform_user_id="provider-123")
    make_x_connection(
        db,
        test_user,
        platform_user_id="provider-123",
        ownership_exempt=True,
    )

    test_user.is_test_user = False
    with pytest.raises(HTTPException) as caught:
        sync_social_account_ownership_exemption(db, test_user)

    assert caught.value.status_code == 409
