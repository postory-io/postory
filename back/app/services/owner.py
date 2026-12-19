"""The owner of an installation, and who may make an account on it.

An installation set up with OWNER_CODE belongs to nobody until someone signs up by email with that code: that
account is its admin. The claim is one row with a fixed key, so of two sign-ups at once the database lets one in,
and the code opens nothing afterwards. An installation with no such code (the cloud) has no owner to wait for.
"""

import secrets
from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.models.install_owner import InstallOwner
from app.models.user import User
from app.services.coded_http_error import OWNER_CODE_REFUSED, CodedHTTPException


def is_awaited(db: Session) -> bool:
    return bool(settings.owner_code) and db.get(InstallOwner, 1) is None


def is_owner(db: Session, user_id) -> bool:
    row = db.get(InstallOwner, 1)
    return row is not None and row.user_id == user_id


def _refused() -> CodedHTTPException:
    return CodedHTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="The setup code is not right. It is OWNER_CODE in the .env file on the server.",
        code=OWNER_CODE_REFUSED,
    )


def check_code(code: Optional[str]) -> None:
    if not secrets.compare_digest((code or "").strip().encode(), (settings.owner_code or "").encode()):
        raise _refused()


def claim(db: Session, user: User) -> None:
    """Makes ``user``, a new row of this transaction, the owner; commits nothing."""
    user.is_admin = True
    db.flush()
    try:
        with db.begin_nested():
            db.add(InstallOwner(id=1, user_id=user.id))
    except IntegrityError:
        db.rollback()
        raise _refused() from None


def refuse_closed_registration(db: Session) -> None:
    """For a way to sign up that carries no setup code (Google, X)."""
    if is_awaited(db):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Make the owner's account first: sign up with an email address and the setup code.",
        )
    if not settings.registration_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Registration is currently closed. Please log in with an existing account.",
        )
