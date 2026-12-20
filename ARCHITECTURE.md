# Architecture

A map of where things are, for finding your way in. The code's own docstrings carry the details.

## The running pieces

`docker-compose.yml` starts these services:

| Service | What it runs | Code |
|---|---|---|
| `proxy` | Caddy: the one public address, https certificates; `/api`, `/mcp`, `/.well-known` to `back`, the file store's bucket path to `files`, the rest to `front` | `Caddyfile` |
| `front` | Next.js (App Router): every page of the app | `front/` |
| `back` | FastAPI under uvicorn: the app's API, the public REST API v1, the MCP server | `back/app/main.py`, `back/app/serving.py` |
| `worker` | Celery worker: publishing (queue `publish`) and every background job (queue `celery`) | `back/app/celery_app.py`, `back/app/tasks/` |
| `beat` | Celery beat: the schedule of periodic jobs | `back/app/celery_schedule.py` |
| `agent-worker` | The chat turn worker: runs Postory Agent turns taken from Redis, many at once on one event loop | `back/app/turn_worker/` |
| `migrate` | `alembic upgrade heads` before the app starts | `back/alembic/` |
| `postgres` | PostgreSQL with pgvector (embeddings for search in your own posts) | |
| `redis` | Celery's broker, the turn queue, locks, caches, OAuth state | |
| `files`, `bucket` | An S3-compatible store for media, and the one-off job that makes its bucket | `back/scripts/make_bucket.py` |
| `ai-bridge` | Optional (`COMPOSE_PROFILES=subscriptions`): the official Claude, ChatGPT, Grok and Gemini command-line apps, so AI can run on a person's own subscription | `local_ai/` |

## Back end (`back/app`)

- `main.py` — the FastAPI app: middleware, routers, the MCP mount, startup checks. `config.py` and
  `config_edition.py` — every setting, read from the environment (`.env`); callback addresses follow from
  `FRONTEND_URL`.
- `api/routes/` — the app's own API, one module per area (posts, calendar, media, accounts, settings, chat…).
  `api/routes/v1/` — the **public REST API v1**, authorised by `pst_` API keys (`api/api_key_auth.py`), errors as
  `application/problem+json` (`api/v1_invoke.py`); its OpenAPI document is `back/openapi.v1.json`.
- `mcp/` — the **MCP server** (FastMCP, `mcp/server.py`), mounted at `/mcp`: OAuth for AI apps, one module per group
  of operations (`*_ops.py`), the cards ChatGPT and other hosts render (`card_host.py`). MCP operations and REST v1
  routes call the same services as the app, so the three surfaces keep the same rules.
- `models/` — SQLAlchemy models. `schemas/` — Pydantic request and response models.
- `services/` — the domain logic. The larger groups:
  - `networks/` — one **provider per social network** (`registry.py` is the list): limits, media rules, capabilities,
    what each network offers. `connectors/` and the `*_connector*.py` modules — connecting accounts (OAuth) and
    talking to each network's API.
  - `publish/` and `tasks/publisher/` — delivery: a due post's parts go to each account, with retries that never
    post twice, and results recorded per network.
  - `posts/`, `post_review/`, `feeds/`, `webhooks/` — posts and drafts, review links, RSS feeds into drafts,
    outgoing webhooks.
  - `images/`, `videos/`, `audio/`, `media*.py` — the media library, AI images and videos, processing (FFmpeg/PyAV).
  - `llm/` — every model call: OpenRouter, Gemini, and the local subscription bridge (`local_ai*.py`).
  - `tool_connectors/` — outside MCP servers a person connects for the agent (Notion, Canva…).
  - `cloud_link/` — linking this server to a Postory Cloud account: sync of posts, media and records, publishing
    through the cloud's channels, AI on the cloud's credits.
  - `x_data/`, `bluesky/`, `mastodon/`, `telegram_channels/`, `discord_servers/` — per-network reading and connect flows.
- `agents/` — the **Postory Agent**. `agents/graph/` holds the turn's pipeline: routing a message
  (`intent_router.py`), writing posts (`pipeline/`), formatting for each network (`format_post.py`), planning and
  placing posts on the calendar (`schedule_*`), images and video. `agents/tools/` — what the agent can read and do.
- `tasks/` — Celery tasks: due posts, token refresh, imports, analytics refresh, media cleanup, retention, feeds,
  webhooks, cloud sync.
- `templates/email/` — the letters. `locales/` — the server's own translated lines.
- `edition.py` — which edition runs. This repository is the open edition; the hosted Postory Cloud adds its own
  modules (billing, plans) over the same code, so a core module sometimes has a deliberately plain answer (no plan,
  no limit).

Tests: `back/tests/` (unit and `integration/`), run with pytest against a real PostgreSQL; `tests/conftest.py`
makes the test databases.

## Front end (`front/src`)

- `app/[lang]/` — the App Router, every route under a language prefix (English has none):
  - `(protected)/` — the signed-in app: Home and Studio chats, Calendar, Media library, Analytics, accounts.
  - `settings/` — Settings: channels, AI apps (MCP, API keys, webhooks, feeds), skills, elements, Postory Cloud.
  - `(auth)/`, `auth/` — sign-in and sign-up, Google and X sign-in callbacks.
  - `accounts/<network>/callback/` — where each network returns after a connect.
  - `docs/api/` — the REST API reference, served by the app itself.
  - `p/`, `share/` — public post preview and shared chat pages.
- `components/` — UI by area (`post/` the composer, `calendar/`, `chat/`, `studio/`, `media/`, `settings/`,
  `ui/` shared pieces). `services/` — typed clients for the back end's API; `types/api.generated.ts` is generated
  from `back/openapi.json`.
- `lib/i18n/` and `locales/` — twenty languages, English first; `front/scripts/i18n.mjs` manages translations.
- `edition/` — what differs between this edition and the hosted one (site address, support email, what is sold).

Tests: Vitest with Testing Library (`*.test.ts(x)` beside the code, `src/test/` the shared setup).

## How a scheduled post goes out

1. The composer, the agent, MCP or REST v1 save a post with its parts per account.
2. `beat` runs `check-due-posts` every 30 seconds; due deliveries go to the `publish` queue.
3. The worker asks the network's provider (`services/networks/`) how to send it, sends it through the connector,
   and records the result; a failure gets a code the interface explains and, where safe, a retry.
4. On a server linked to Postory Cloud, a delivery for an account connected there is sent by the cloud instead
   (`services/cloud_link/deliveries.py`), and its result comes back.

## How a chat turn runs

The front posts a message → the API stores it and queues a turn in Redis → `agent-worker` takes it, runs the agent's
pipeline with the models chosen in `services/llm/`, and streams progress back → the front shows the reply, the posts
it made and its cards.

## Generated files

`back/openapi.json`, `back/openapi.v1.json`, `front/src/types/api.generated.ts`, `front/src/content/api/reference.json`
and `front/src/locales/public/` are generated from the code; change the code, not them.
