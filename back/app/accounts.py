"""Accounts from the server's own shell, for what nobody can do from outside:

    python -m app.accounts reset-password <email>   a new password, printed once; every sign-in ends
    python -m app.accounts confirm <email>          the address is this person's: letters and sign-in by it work
    python -m app.accounts owner <email>            this account runs the installation, and is its admin
"""

import argparse
import secrets
import sys

from sqlalchemy import func
from sqlalchemy.orm import Session

import app.models  # noqa: F401  (every table, for the foreign keys)
from app.config import settings
from app.database import SessionLocal
from app.models.install_owner import InstallOwner
from app.models.user import User
from app.services.session_revocation import revoke_user_tokens
from app.utils.security import hash_password


def reset_password(db: Session, user: User) -> str:
    password = secrets.token_urlsafe(12)
    user.password_hash = hash_password(password)
    revoke_user_tokens(db, user, reason="password_reset")
    return f"New password for {user.email}: {password}"


def confirm(db: Session, user: User) -> str:
    if not user.is_email_verified:
        user.mark_email_verified()
        user.email_verification_token = None
        user.email_verification_expires = None
    return f"{user.email} is confirmed."


def make_owner(db: Session, user: User) -> str:
    if not settings.owner_code:
        sys.exit("This installation has no OWNER_CODE, so it has no owner.")
    # Two transfers at once go one after the other: the second takes the place from the first's account.
    row = db.get(InstallOwner, 1, with_for_update=True)
    db.refresh(user, with_for_update=True)
    # The place changes hands also when its former owner deleted their account (no user left on the row):
    # the subscriptions they signed in here stay signed in until somebody signs them out.
    changed = row is not None and row.user_id != user.id
    before = db.get(User, row.user_id) if changed and row.user_id else None
    if before is not None:  # the owner's logins and rights go with the place
        before.is_admin = False
        before.agent_preferences = {k: v for k, v in (before.agent_preferences or {}).items()
                                    if k != "local_subscriptions"} or None
        revoke_user_tokens(db, before, reason="owner_changed")
    if not user.is_admitted:
        user.admitted_unconfirmed = True
        # Links mailed to the address nobody confirmed must not open the owner's account.
        user.email_verification_token = user.email_verification_expires = None
        user.password_reset_token = user.password_reset_expires = None
    user.is_admin = True
    db.merge(InstallOwner(id=1, user_id=user.id))
    if changed:
        former_id = before.id if before is not None else None
        _after_commit.append(lambda: _hand_over(former_id))
    return f"{user.email} now owns this installation."


#: What a command does once its change is committed.
_after_commit: list = []


def _hand_over(former_id) -> None:
    """What the installation lent its former owner goes with the place: the link made from
    POSTORY_CLOUD_KEY (the next owner gets it from the same key) and the subscriptions signed in
    on this server."""
    from app.models.sync import CloudLink
    from app.services.cloud_link import link as links

    with SessionLocal() as db:
        former = db.get(User, former_id) if former_id else None
        link = db.get(CloudLink, former_id) if former_id else None
        if former is not None and link is not None and link.from_env:
            links._end(db, former, link)
            print("The Postory Cloud link made from POSTORY_CLOUD_KEY moves to the new owner within minutes.")
    _end_ai_pass()
    _sign_out_subscriptions()


def _end_ai_pass() -> None:
    """The AI pass was the former owner's account's: the new owner's link makes its own."""
    from app.services import ai_access

    try:
        ai_access.drop()
    except Exception:  # noqa: BLE001 - Redis away: the pass names its owner and is not used for another
        print("The former owner's Postory Cloud AI pass could not be ended now; it ends within a minute.")


def _sign_out_subscriptions() -> None:
    from app.services.llm import local_ai
    from app.services.llm.local_ai_access import bridge_available, permissions

    if not bridge_available():
        print("The AI subscriptions bridge is not running, so the former owner's subscriptions were not signed "
              "out. Start the ai-bridge service and sign them out in Settings, or delete the ai-auth volume.")
        return
    # This command acts for the server, not for a user who turned providers on: every provider is open to it.
    with permissions({"local_subscriptions": {p: True for p in local_ai.PROVIDERS}}):
        _sign_out_each(local_ai)
    local_ai.forget_status()


def _sign_out_each(local_ai) -> None:
    from app.services.llm.local_ai_contracts import BRIDGE_PROVIDERS

    for provider in BRIDGE_PROVIDERS:
        try:
            local_ai.sign_in(provider, "cancel")
        except Exception:  # noqa: BLE001 - nothing was waiting
            pass
        try:
            view = local_ai.sign_in(provider, "logout")
        except Exception:  # noqa: BLE001
            view = {"state": "failed"}
        if view.get("state") == "failed":
            print(f"{provider}: not signed out, so the new owner could use it. Start the ai-bridge "
                  "service and sign it out in Settings, or delete the ai-auth volume.")


COMMANDS = {"reset-password": reset_password, "confirm": confirm, "owner": make_owner}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.accounts", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=COMMANDS)
    parser.add_argument("email")
    args = parser.parse_args(argv)
    with SessionLocal() as db:
        user = db.query(User).filter(func.lower(User.email) == args.email.strip().lower()).one_or_none()
        if user is None:
            sys.exit(f"No account uses {args.email}.")
        said = COMMANDS[args.command](db, user)
        db.commit()
        print(said)
    while _after_commit:
        _after_commit.pop(0)()


if __name__ == "__main__":
    main()
