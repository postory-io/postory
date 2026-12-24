"""ChatGPT 6.3 Astra replaces ChatGPT 6.2 Sol, and Gemini Helium joins the catalogue

Revision ID: aimodels12
Revises: madefrom01
Create Date: 2026-12-23

Registry-only (no schema change). The ``chatgpt`` slug stays, so saved
selections keep resolving; the UPDATE matches the row's current api_name, so a row an admin
already changed is left alone. ``gemini-helium`` is a new row right after Gemini 4 Neon.

The API and the workers cache these rows: restart ``back``, ``agent-worker`` and
``celery-worker`` after applying it.
"""

from alembic import op

revision = "aimodels12"
down_revision = "madefrom01"
branch_labels = None
depends_on = None


def _chatgpt(old: tuple[str, str], new: tuple[str, str]) -> None:
    (old_version, old_family), (version, family) = old, new
    op.execute(f"""
        UPDATE ai_models
        SET name = 'ChatGPT {version} {family}',
            api_name = 'gpt-{version}-{family.lower()}',
            description = 'OpenAI GPT-{version} {family}',
            version = '{version}'
        WHERE slug = 'chatgpt'
          AND provider = 'openai'
          AND api_name = 'gpt-{old_version}-{old_family.lower()}'
    """)


def upgrade() -> None:
    _chatgpt(("6.2", "Sol"), ("6.3", "Astra"))
    op.execute("""
        UPDATE ai_models SET "order" = "order" + 1
        WHERE "order" > (SELECT "order" FROM ai_models WHERE slug = 'gemini-pro')
    """)
    op.execute("""
        INSERT INTO ai_models (slug, name, description, version, is_disabled, provider, api_name,
                               "order", reasoning_effort)
        SELECT 'gemini-helium', 'Gemini Helium', 'Google Gemini Helium - Fast and concise', NULL, false,
               'google', 'gemini-helium',
               COALESCE((SELECT "order" + 1 FROM ai_models WHERE slug = 'gemini-pro'),
                        (SELECT MAX("order") + 1 FROM ai_models), 1),
               'medium'
    """)


def downgrade() -> None:
    op.execute("""
        UPDATE ai_models SET "order" = "order" - 1
        WHERE "order" > (SELECT "order" FROM ai_models WHERE slug = 'gemini-helium')
    """)
    op.execute("DELETE FROM ai_models WHERE slug = 'gemini-helium'")
    _chatgpt(("6.3", "Astra"), ("6.2", "Sol"))
