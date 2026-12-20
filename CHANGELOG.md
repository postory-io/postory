# Changelog

Every release of Postory's open edition, newest first. Versions follow [semantic versioning](https://semver.org);
how to update: [docs/updating.md](docs/updating.md). A step you must take by hand is marked **Action needed**.

<!-- Each release:

## [x.y.z] — YYYY-MM-DD

### Action needed
- (only when there is one)

### Added
### Changed
### Fixed
### Security

-->

## [Unreleased]

## [1.1.1] — 2026-12-20

### Changed
- The README and the subscriptions guide warn that using an AI subscription outside the provider's own apps may go
  against its terms; the README says how to get each network's keys and links the Discord server.

## [1.1.0] — 2026-12-20

### Added
- The sources and build scripts of the GPL and LGPL components in each published image come with it, as
  `postory-back:<version>-sources` and `postory-front:<version>-sources` (see THIRD_PARTY_NOTICES.md).

### Changed
- Reading the replies to answer through an API key (MCP and REST) no longer tells the AI app to wait for a yes before
  sending: the key is the consent. A signed-in AI app is asked as before.

### Fixed
- With a local Ollama model the chat no longer fails with "turn on a larger model" when the model answers empty: the
  retry now tells it that only the listed tools run and that posts go through `apply_actions`.

### Security
- The subscription bridge (`ai-bridge`) and the command-line apps in it run as an unprivileged user, not root. Your
  logins are kept: rebuild it (`docker compose build ai-bridge`) and `docker compose up -d`. If you go back to 1.0.0,
  give the logins back to root first, before `git checkout`: `docker compose stop ai-bridge`, then
  `docker compose run --rm --no-deps --entrypoint chown ai-bridge-init -R 0:0 /auth`.

## [1.0.0] — first public release

The open edition of Postory, to run on your own server with your own keys.

### Added
- The Postory Agent: a chat that writes posts and threads for each network, draws images, makes short videos, plans
  a week and puts the posts on the calendar; in the composer, an assistant that rewrites the post you are editing.
- Calendar and composer: drafts, scheduling, posting slots, repeating posts, labels, first comments and threads, each
  network's settings and preview, and preview links to share for approval.
- Publishing to Bluesky and Mastodon with no setup, and to X, Threads, LinkedIn, Instagram, Facebook Pages, YouTube,
  Pinterest and Telegram with an app of your own at each network ([docs/networks/](docs/networks/README.md)).
- Media library with folders, uploads, AI images and AI video; Analytics where a network provides the numbers.
- An MCP server for ChatGPT, Claude, Cursor and other AI apps, the REST API v1 with API keys, webhooks and RSS feeds.
- Twenty interface languages.
- Linking to Postory Cloud: channels connected there publish what your server schedules, and its AI works from your own server.
- One-command install (`install.sh`), `setup.sh`, backup and restore scripts, images for amd64 and arm64, and guides
  for Coolify and Dokploy.
- A weekly anonymous install count, off with `POSTORY_TELEMETRY=off` ([SELF_HOSTING.md → Install count](SELF_HOSTING.md#install-count)).
