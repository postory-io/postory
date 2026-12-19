"""The database as it stands at the open edition's first release: its tables and the rows they start with.

Revision ID: syncjournal01
"""

from pathlib import Path

from alembic import op

revision = "syncjournal01"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(Path(__file__).with_name("start.sql").read_text())


def downgrade() -> None:
    raise RuntimeError("The first migration: drop the database instead.")
