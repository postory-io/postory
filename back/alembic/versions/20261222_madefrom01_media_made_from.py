"""media_assets.made_from: what an image put on a background was made from

Revision ID: madefrom01
Revises: aimodels11
Create Date: 2026-12-22

Additive: a nullable column (no rewrite, no backfill: NULL is "a file as it came") and a partial index
over the few rows that have it.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "madefrom01"
down_revision = "aimodels11"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("media_assets", sa.Column("made_from", JSONB(none_as_null=True), nullable=True))
    op.create_index("ix_media_assets_made_from", "media_assets", ["user_id"],
                    postgresql_where=sa.text("made_from IS NOT NULL"))


def downgrade() -> None:
    op.drop_index("ix_media_assets_made_from", table_name="media_assets")
    op.drop_column("media_assets", "made_from")
