"""Claude Sonnet 5.6 and Claude Opus 5.6 replace Claude 5.5 in their catalogue rows

Revision ID: aimodels11
Revises: syncfiledel01
Create Date: 2026-12-22

Registry-only (no schema change). Both came out 2026-12-21 at their predecessor's price
($2/$10 and $4/$20 per million tokens); the slugs and the medium effort stay, so saved
selections keep resolving. Each UPDATE matches the row's slug and its current
provider/api_name, so a row an admin already changed is left alone.

The API and the workers cache these rows: restart ``back``, ``agent-worker`` and
``celery-worker`` after applying it.
"""

from alembic import op

revision = "aimodels11"
down_revision = "syncfiledel01"
branch_labels = None
depends_on = None


def _move(slug: str, family: str, tagline: str, old: str, new: str) -> None:
    op.execute(f"""
        UPDATE ai_models
        SET name = 'Claude {family} {new}',
            api_name = 'claude-{slug}-{new}',
            description = '{family} {new} - {tagline}',
            version = '{new}'
        WHERE slug = '{slug}'
          AND provider = 'anthropic'
          AND api_name = 'claude-{slug}-{old}'
    """)


def upgrade() -> None:
    _move("sonnet", "Sonnet", "Fast and intelligent", "5.5", "5.6")
    _move("opus", "Opus", "Most capable model", "5.5", "5.6")


def downgrade() -> None:
    _move("sonnet", "Sonnet", "Fast and intelligent", "5.6", "5.5")
    _move("opus", "Opus", "Most capable model", "5.6", "5.5")
