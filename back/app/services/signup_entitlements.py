"""What a new account is given once its identity is proven: nothing to give here."""

from sqlalchemy.orm import Session

from app.models.user import User


def apply_signup_entitlements(db: Session, user: User) -> None:
    return None
