"""A library file's delete reaches the other side of a linked copy.

Revision ID: syncfiledel01
Revises: syncjournal01

A library file is deleted by marking its row (``deleted_at``), which ``syncjournal01``'s trigger noted as a
change like any other: the copy asked ``deleted``, found no delete, and the file stayed on Postory Cloud.
The mark is now noted as the delete. What happens to a marked row afterwards (its folder deleted) is no change
to the file: noted, it would clear ``swept`` and take the other side's copy of a file only swept for room.
"""

from alembic import op

revision = "syncfiledel01"
down_revision = "syncjournal01"
branch_labels = None
depends_on = None

_NOTE = """
CREATE OR REPLACE FUNCTION sync_note() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    gone boolean := TG_OP = 'DELETE';
    rec jsonb;
    owner uuid;
    target uuid;
    own boolean := TG_ARGV[1] = 'id';
BEGIN
    IF gone THEN rec := to_jsonb(OLD); ELSE rec := to_jsonb(NEW); END IF;
{marked}    target := (rec ->> TG_ARGV[1])::uuid;
    owner := (rec ->> 'user_id')::uuid;
    IF owner IS NULL THEN
        SELECT user_id INTO owner FROM posts WHERE id = target;
    END IF;
    IF owner IS NULL OR target IS NULL OR NOT EXISTS (SELECT 1 FROM sync_journals WHERE user_id = owner) THEN
        RETURN NULL;
    END IF;
    INSERT INTO sync_changes AS c (user_id, kind, row_id, xid, seq, deleted, changed_at, swept)
    VALUES (owner, TG_ARGV[0], target, pg_current_xact_id(), nextval('sync_changes_seq'), gone AND own,
            clock_timestamp(), coalesce(current_setting('postory.sweep', true), '') = 'on')
    ON CONFLICT (user_id, kind, row_id) DO UPDATE
        SET xid = EXCLUDED.xid, seq = nextval('sync_changes_seq'), changed_at = EXCLUDED.changed_at,
            swept = EXCLUDED.swept OR (c.swept AND gone),
            -- a part that goes with its post must not bring the post back
            deleted = CASE WHEN own THEN EXCLUDED.deleted ELSE c.deleted END;
    RETURN NULL;
END $$
"""

_MARKED = """    IF TG_TABLE_NAME = 'media_assets' AND TG_OP = 'UPDATE' AND rec ->> 'deleted_at' IS NOT NULL THEN
        IF to_jsonb(OLD) ->> 'deleted_at' IS NOT NULL THEN
            RETURN NULL;
        END IF;
        gone := true;
    END IF;
"""


def upgrade() -> None:
    op.execute(_NOTE.replace("{marked}", _MARKED))


def downgrade() -> None:
    op.execute(_NOTE.replace("{marked}", ""))
