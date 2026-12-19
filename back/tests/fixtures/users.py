"""User, connection and auth-header fixtures — §0.4 (thin wrappers over the factories)
and the peer-tenant fixtures §94 relies on.
"""

from __future__ import annotations

import pytest

from tests.factories import (
    auth_headers,
    make_paid_user,
    make_threads_connection,
    make_user,
    make_x_connection,
)


# --------------------------------------------------------------------------- #
# 7. Shared fixtures — thin wrappers over factories.
# --------------------------------------------------------------------------- #
@pytest.fixture()
def user(db):
    return make_user(db)


@pytest.fixture()
def admin(db):
    return make_user(db, is_admin=True)


@pytest.fixture()
def pro_user(db):
    return make_paid_user(db, plan="pro")


@pytest.fixture()
def x_connection(db, user):
    return make_x_connection(db, user)


@pytest.fixture()
def threads_connection(db, user):
    return make_threads_connection(db, user)


@pytest.fixture()
def as_user(user):
    return auth_headers(user)


@pytest.fixture()
def as_admin(admin):
    return auth_headers(admin)


# --- §94 security fixtures -------------------------------------------------- #
@pytest.fixture()
def second_user(db):
    """A genuine peer tenant. Never the admin — admins cross tenants by design on
    some admin views, which silently inverts the assertion."""
    return make_user(db)


@pytest.fixture()
def second_user_token(second_user):
    from app.utils.security import create_access_token

    return create_access_token(str(second_user.id))


@pytest.fixture()
def banned_user(db):
    return make_user(db, status="banned")


@pytest.fixture()
def suspended_user(db):
    return make_user(db, status="suspended")


@pytest.fixture()
def unverified_user(db):
    return make_user(db, is_email_verified=False)
