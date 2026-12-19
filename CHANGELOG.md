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
