# Contributing to Postory

Thank you for helping. Bug reports, fixes, translations, network guides and new features are all welcome.

## Where to start

- Tasks labelled [good first issue](https://github.com/postory-io/postory/labels/good%20first%20issue) are small and well scoped;
  [help wanted](https://github.com/postory-io/postory/labels/help%20wanted) ones need more hands or a test on your setup. Comment on
  the issue to take it, so two people do not do the same work.
- Not sure yet? Talk it through in [Discussions → Contributing](https://github.com/postory-io/postory/discussions/categories/contributing).
- Questions about running Postory go to [Discussions → Q&A](https://github.com/postory-io/postory/discussions/categories/q-a), not to an issue.

## Before you start

- **A bug:** open an issue with the bug form: what you did, what you expected, what happened, and the logs
  (`docker compose logs back worker agent-worker`). Remove keys and personal data from them.
- **A feature or a new network:** open an issue first and say what you want to do. We agree on the shape before you
  spend time on code, so your pull request is not turned away for something a short talk would have settled.
- **A security problem:** never in a public issue. See [SECURITY.md](SECURITY.md).

## How pull requests are merged here

This repository is published from Postory's main repository, which also holds the hosted service. So a pull request
is reviewed and discussed here, on GitHub, as usual, but it is not merged with GitHub's button:

1. Once it is approved, a maintainer imports your commits, unchanged and under your name, into the main repository.
2. The next sync publishes them here, and GitHub marks your pull request as **merged**, with your commits in the
   history.

On your first pull request GitHub holds the **CI** run until a maintainer approves it; that wait is normal, not a failure.
It can take a few days between approval and the sync. Please do not rebase or force-push after approval: the import
pins the exact commit that was reviewed.

## The Contributor License Agreement

Your first pull request asks you to sign the [Contributor License Agreement](CLA.md) by leaving a comment: post exactly the
sentence the bot gives (`I have read the CLA Document and I hereby sign the CLA`). If the **CLA** check stays red afterwards,
comment `recheck`. Every author of a commit in the pull request signs once, with the GitHub account the commits are linked to.
A bot checks it. You keep the copyright of your work. The agreement lets Postory use your contribution in the open edition
under the AGPL and also in other products under other terms, including the hosted Postory Cloud. A pull request
cannot be imported until it is signed.

## Running it while you work

With Docker alone, from this checkout:

```sh
./setup.sh                                       # once, as for any install
make dev                                         # the app at the address setup.sh printed, reloading on every save
make test-back ARGS=tests/unit/services          # pytest, in a test database of its own
make test-front ARGS=src/components/auth         # vitest
make lint-front                                  # eslint over front/src (older files still have findings: read your own)
make down                                        # stop it; your data stays
```

`docker-compose.dev.yml` says what each of them runs. A change under `back/app` restarts the API and the workers; one
under `front/src` shows in the browser at once.

Without Docker, as [CI](.github/workflows/ci.yml) runs them on every pull request:

**Back end** (Python 3.12, FFmpeg and libpq, a PostgreSQL with pgvector and a Redis or Valkey — for example
`docker run -d -p 5432:5432 -e POSTGRES_USER=postory -e POSTGRES_PASSWORD=postory pgvector/pgvector:pg17` and
`docker run -d -p 6379:6379 valkey/valkey:9-alpine`; the harness makes its own test databases from that one):

```sh
cd back
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
export DATABASE_URL=postgresql://postory:postory@localhost:5432/postory REDIS_URL=redis://localhost:6379/0
python -m pytest tests/path/to/test_file.py
```

**Front end** (Node 22):

```sh
cd front
npm ci
node scripts/i18n.mjs check
npx vitest run src/path/to/file.test.ts
npx eslint <the files you changed>                # as CI does: older files still have findings
npx next typegen && NODE_OPTIONS=--max-old-space-size=4096 node scripts/typecheck-build.mjs
```

## What a good pull request looks like

- One change, with a title that says what it does and a description that says why.
- Tests for what it changes: a bug fix comes with the test that would have caught it.
- **One feature, every surface.** Whatever a person can do by hand in the app, the Postory Agent, the MCP server and
  the REST API (`/api/v1`) can do too, with the same rules. A new or changed capability changes all of them in the
  same pull request; say in the description if one cannot take it and why.
- **Every language.** New or changed interface text is written in English in `front/src/locales/en.json` and
  translated into every other language in the same pull request (below). The REST API reference, server error
  details and the agent's fixed lines stay English.
- The layout of the code is in [ARCHITECTURE.md](ARCHITECTURE.md).

## Translations

The interface speaks the twenty languages in `front/src/lib/i18n/config.ts`. Every key lives in
`front/src/locales/<language>.json`, English first. To add or fix a translation:

```sh
cd front && npm ci
node scripts/i18n.mjs todo app uk > app.uk.txt     # the app's lines with no Ukrainian: "12|key|English"
# translate each line you take into done.txt as "12|translation"
node scripts/i18n.mjs put app uk done.txt --todo app.uk.txt
node scripts/i18n.mjs public                       # rewrites the files public pages load
node scripts/i18n.mjs check                        # must print ok
```

Use the words in `front/src/locales/glossary/` for product terms. A pull request that only touches a locale file is
the easiest kind to review: corrections from native speakers are very welcome.

## A new social network

Networks live in `back/app/services/networks/` (one provider each, registered in `registry.py`), with the connect and
publish code under `back/app/services/connectors/`, a callback page under `front/src/app/[lang]/accounts/<network>/`,
and a setup guide in `docs/networks/`. Open an issue with the network request form first.
