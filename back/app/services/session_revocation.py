"""Revoking issued JWTs by bumping ``users.token_version``.

The access token is a 30-day HS256 bearer with no server-side session record, so
before this there was no way to invalidate one short of rotating the global
signing key. ``token_version`` is the per-user lever: it rides in the token as
the ``ver`` claim, `app.api.deps.token_version_matches` re-checks it against the
row on every authenticated request, and incrementing it kills every token issued
for that user up to that moment.

**What this deliberately does not do.** A plain logout stays client-side. There
is no per-token identity to revoke — the only granularity available is "all of
this user's tokens" — so wiring plain logout to a bump would sign the user out of
their phone every time they closed a laptop tab. `/auth/logout-all` is the
explicit lever for that, and the automatic bumps below are the cases where
killing every session is the *point*:

* password change / reset — the credential that minted those tokens is gone
* ban / suspend            — the account is supposed to stop working now
"""

import logging

from sqlalchemy.orm import Session

from app.models.user import User

logger = logging.getLogger(__name__)


def revoke_user_tokens(db: Session, user: User, *, reason: str) -> int:
    """Invalidate every JWT previously issued to ``user``.

    Does not commit — the caller owns the transaction, so the revocation lands
    atomically with whatever prompted it (a password write, a status change).
    Committing here would let the password write roll back while the sessions
    stayed dead.

    Returns the new token version.
    """
    # ``or 0`` guards a row that predates the column — a restore of an older
    # dump, or a fixture that INSERTs without defaults. NULL + 1 is NULL, which
    # would then fail the equality check for every token forever.
    user.token_version = (user.token_version or 0) + 1
    db.add(user)

    logger.info(
        "Revoked all sessions for user %s (%s), token_version -> %s",
        user.id,
        reason,
        user.token_version,
    )
    return user.token_version
