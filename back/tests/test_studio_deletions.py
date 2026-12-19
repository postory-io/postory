"""Content-free deletion records (studio_deletions) and account-data handling.

Old Formatter tombstones (kind ``formatter``) keep reading and erasing alike
until retention takes them.
"""

import pytest
from datetime import datetime, timezone

from app.models.studio_deletion import StudioDeletion
from app.services.user_export import export_user_data
from app.services import user_deletion
from tests.factories import make_user

pytestmark = pytest.mark.integration


def _tombstone(owner, *, kind="formatter"):
    now = datetime.now(timezone.utc)
    return StudioDeletion(
        user_id=owner.id, kind=kind, object_id=str(owner.id), surface=None,
        created_at=now, last_activity_at=now, user_turns=0,
        has_first_message=True, run_count=0,
    )


def test_export_includes_only_users_own_deletion_facts(db, user, second_user):
    db.add(_tombstone(user))
    db.flush()

    exported = export_user_data(db, user.id)["tables"]
    assert exported["studio_deletions"][0]["object_id"] == str(user.id)
    assert "studio_deletions" not in export_user_data(db, second_user.id)["tables"]


def test_account_erasure_removes_only_its_tombstones(db, monkeypatch):
    target, other = make_user(db), make_user(db)
    for owner in (target, other):
        db.add(_tombstone(owner))
    db.flush()
    monkeypatch.setattr(user_deletion, "delete_person", lambda _: None)

    user_deletion.purge_user_data(db, target)

    assert db.query(StudioDeletion).filter(StudioDeletion.user_id == target.id).count() == 0
    assert db.query(StudioDeletion).filter(StudioDeletion.user_id == other.id).count() == 1
