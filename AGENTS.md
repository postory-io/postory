# Working on Postory with an AI coding agent

Postory is an open-source AI social media scheduler that also creates the content: a FastAPI back end (`back/`,
Python 3.12), a Next.js front end (`front/`, Node 22), Celery workers, PostgreSQL with pgvector and Redis. The map of
the code is [ARCHITECTURE.md](ARCHITECTURE.md); how to contribute is [CONTRIBUTING.md](CONTRIBUTING.md).

## Run and test

```sh
./setup.sh                                 # once: writes .env
make dev                                   # the app with hot reload (docker-compose.yml + docker-compose.dev.yml)
make test-back ARGS=tests/unit/<path>      # pytest in its own test database; always from back/ without make
make test-front ARGS=src/<path>            # vitest
cd front && npx eslint <changed files>     # CI lints only the files a change touches
cd front && npx next typegen && node scripts/typecheck-build.mjs   # types (a plain tsc stops on old test files)
make down
```

Without Docker: [CONTRIBUTING.md → Running it while you work](CONTRIBUTING.md#running-it-while-you-work). No test
calls a real model API; CI has no keys.

## Rules a change must keep

- **One feature, every surface.** What a person can do by hand in the app, the Postory Agent (`back/app/agents`),
  the MCP server (`back/app/mcp`, one `tools_*.py` per group) and the REST API v1 (`back/app/api/routes/v1`) can do
  too, with the same rules, in the same change. `tests/unit/api_v1/test_manual_parity.py` checks the operations
  exist.
- **Twenty languages.** New interface text goes in English into `front/src/locales/en.json` and is translated into
  every other locale in the same change: `node scripts/i18n.mjs todo|put`, then `public`, then `check` must print
  `ok` (run in `front/`; terms from `front/src/locales/glossary/`). The REST API reference, server error details and
  the agent's fixed lines stay English.
- **Generated files are never edited by hand.** Regenerate them, from `back/` in the back container unless noted:

  | File | Command |
  |---|---|
  | `back/openapi.json`, `back/openapi.v1.json` | `python -m scripts.dump_openapi` |
  | `front/src/content/api/openapi.v1.json`, `reference.json` | `python -m scripts.dump_api_reference` (after the line above) |
  | `back/contracts/*.json` | `python -m scripts.dump_contracts` |
  | `front/src/types/api.generated.ts` | `cd front && npm run types:api` |
  | `front/src/locales/public/**` | `cd front && node scripts/i18n.mjs public` |

  Golden tests rewrite their own file when run with their variable set: `REGEN_TOOL_MANIFEST_GOLDEN=1`
  (`tests/unit/mcp/test_tool_manifest.py`), `REGEN_V1_ROUTES_GOLDEN=1` (`tests/unit/api_v1/test_v1_routes.py`),
  `REGEN_SERVER_STRINGS=1` (`tests/unit/contract/test_server_strings.py`), `REGEN_BEAT_GOLDEN=1`
  (`tests/unit/test_beat_schedule_golden.py`), `REGEN_ERROR_ENVELOPES=1`
  (`tests/integration/api/test_error_envelopes.py`).
- **The edition seam.** This repository is the open edition. The hosted Postory Cloud adds its own modules over the
  same paths, so some core modules give a deliberately plain answer (no plan, no price, no limit): `app/edition*.py`,
  `app/config_edition.py`, `app/plans.py`, `app/services/plan_limits/`, `front/src/edition/`. Keep their names and
  signatures, and add no plan or price logic to the core. A shared text that mentions money is written as
  `sold("…")` (`app/edition_text.py`) or a `[$…|…$]` slot (`app/edition_doc.py`); this edition reads it plain.
- **MCP instructions** (`MCP_INSTRUCTIONS` in `back/app/mcp/server.py`) stay under 1000 characters and name only
  tools that exist; `tests/unit/mcp/test_tool_manifest.py` checks both.
- **Migrations** go in `back/alembic/versions`, on top of the newest head (`back/alembic/README`).
- **A new network**: a provider in `back/app/services/networks/` (registered in `registry.py`), its connector in
  `back/app/services/connectors/`, a callback page in `front/src/app/[lang]/accounts/<network>/`, a guide in
  `docs/networks/`.

## Pull requests

One change per pull request, with the test that would have caught the bug. The author signs the [CLA](CLA.md) on
the first one. Maintainers import approved pull requests into Postory's main repository and the next sync marks them
merged, so do not rebase or force-push after approval. Security problems go through [SECURITY.md](SECURITY.md), never
a public issue.
