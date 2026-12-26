"""Gemini 4 Hydrogen and ChatGPT 6.1 Terra join the catalogue

Revision ID: aimodels13
Revises: aimodels12
Create Date: 2026-12-26

Registry-only (no schema change). ``gemini-hydrogen`` is the chat's default while
Claude cannot serve (``services/llm/chat_default``); ``terra`` stands between ChatGPT 6.3 Astra
and GPT-6 Luna in price. New rows, each right after its family's last one; a row an admin already
made under a slug is left as it is.

``grok`` goes from medium to low effort: with the writers' own cap gone the row is what they run at,
and at medium Grok 4.7 thought for 58 s over one short post and past the 120 s limit twice on one edit
(measured 2026-12-26; the cap was there for the same 60 s).

A database made from nothing (a new copy of the open edition) still offered the first seed's Claude Opus 4.6, under
a name the later migrations' guards never matched, and two models taken off the list by hand on production: its
opus row moves to 5.6 and the two are switched off. Rows already past the seed are not touched.

The API and the workers cache these rows: restart ``back``, ``agent-worker`` and
``celery-worker`` after applying it.
"""

from alembic import op

revision = "aimodels13"
down_revision = "aimodels12"
branch_labels = None
depends_on = None


def _add(slug: str, name: str, version: str, description: str, provider: str, api_name: str, after: str) -> None:
    op.execute(f"""
        UPDATE ai_models SET "order" = "order" + 1
        WHERE "order" > (SELECT "order" FROM ai_models WHERE slug = '{after}')
          AND NOT EXISTS (SELECT 1 FROM ai_models WHERE slug = '{slug}')
    """)
    op.execute(f"""
        INSERT INTO ai_models (slug, name, description, version, is_disabled, provider, api_name,
                               "order", reasoning_effort)
        SELECT '{slug}', '{name}', '{description}', '{version}', false, '{provider}', '{api_name}',
               COALESCE((SELECT "order" + 1 FROM ai_models WHERE slug = '{after}'),
                        (SELECT MAX("order") + 1 FROM ai_models), 1),
               'medium'
        WHERE NOT EXISTS (SELECT 1 FROM ai_models WHERE slug = '{slug}')
    """)


def _grok_effort(now: str, before: str) -> None:
    op.execute(f"""
        UPDATE ai_models SET reasoning_effort = '{now}'
        WHERE slug = 'grok' AND reasoning_effort = '{before}'
    """)


def _past_the_seed() -> None:
    op.execute("""
        UPDATE ai_models SET name = 'Claude Opus 5.6', description = 'Opus 5.6 - Most capable model', version = '5.6',
                             api_name = 'claude-opus-5.6', reasoning_effort = 'medium'
        WHERE slug = 'opus' AND api_name = 'claude-opus-4-6'
    """)
    op.execute("""
        UPDATE ai_models SET is_disabled = true
        WHERE (slug, api_name) IN (('kimi-k', 'kimi-k2.5'), ('minimax-m2-1', 'minimax-m2.1'))
    """)


def upgrade() -> None:
    _past_the_seed()
    _add("gemini-hydrogen", "Gemini 4 Hydrogen", "4", "Google Gemini 4 Hydrogen - Fast all-rounder",
         "google", "gemini-4-hydrogen", after="gemini-helium")
    _add("terra", "ChatGPT 6.1 Terra", "6.1", "OpenAI GPT-6.1 Terra - Capable at a low price",
         "openai", "gpt-6.1-terra", after="chatgpt")
    _grok_effort("low", before="medium")


def downgrade() -> None:
    _grok_effort("medium", before="low")
    for slug in ("terra", "gemini-hydrogen"):
        op.execute(f"""
            UPDATE ai_models SET "order" = "order" - 1
            WHERE "order" > (SELECT "order" FROM ai_models WHERE slug = '{slug}')
        """)
        op.execute(f"DELETE FROM ai_models WHERE slug = '{slug}'")
