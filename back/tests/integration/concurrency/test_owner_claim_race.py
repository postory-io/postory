"""Two sign-ups with the setup code at once: the server gets one owner, and the other sign-up no account."""

from __future__ import annotations

from fastapi import HTTPException

from app.models.install_owner import InstallOwner
from app.models.user import User
from app.services import owner
from tests.support.concurrency import RACE_MARKS, race, real_session_local, second_session

pytestmark = RACE_MARKS

EMAILS = ("claim-race-a@corp.test", "claim-race-b@corp.test")


def _side(email):
    def side(sync):
        with second_session() as s:
            user = User(email=email, name="x")
            s.add(user)
            sync()
            owner.claim(s, user)
            s.commit()
            return user.id

    return side


def test_of_two_claims_at_once_one_wins():
    with real_session_local():
        try:
            done = race(_side(EMAILS[0]), _side(EMAILS[1]))
            done.raise_unexpected(HTTPException)
            (winner,) = done.winners()
            with second_session() as s:
                assert s.get(InstallOwner, 1).user_id == winner
                assert [u.id for u in s.query(User).filter(User.email.in_(EMAILS))] == [winner]
        finally:
            with second_session() as s:
                s.query(InstallOwner).delete()
                s.query(User).filter(User.email.in_(EMAILS)).delete()
                s.commit()
