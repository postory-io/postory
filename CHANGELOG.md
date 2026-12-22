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

## [1.6.0] — 2026-12-22

### Added
- TikTok works for everyone who runs Postory, no longer as a preview network: connect it, publish one video or 1 to 35 photos, schedule, send a post to your TikTok inbox as a draft, and see analytics for public videos. It needs your own TikTok developer app and a public https address (see docs/networks/tiktok.md); a linked copy cannot use TikTok through Postory Cloud.
- TikTok in the chat, an AI app, the API and n8n: you confirm every TikTok post on Postory's preview screen, as TikTok requires, and with several TikTok accounts the screens follow one another.
- Seedance 2.6 video model: 720p and 1080p, 4 to 30 seconds, with the same frames, references and sound as before.
- Analytics shows Today and Yesterday, in the app, the chat, MCP, the API and the n8n node.
- The chat takes a video from your media library by its name, to continue, remake, cut, join, upscale or change it, with no attaching first.

### Changed
- Seedance 2.6 replaces Seedance 2.5: a request that still names `bytedance/seedance-2.5` is refused and told the new model. Seedance 2.5 Draft stays for 480p.
- Analytics reaches back one year at most; the two-year period is gone.
- Changing the time of a confirmed TikTok post, from an AI app, the API or the chat, asks for a new confirmation.
- TikTok posts cannot be set to repeat, and a feed that publishes by itself leaves its TikTok posts for you to confirm.

### Fixed
- TikTok photos in PNG or larger than 1080p are turned into JPEG when TikTok fetches them, instead of failing.
- With "Next free slot" and several accounts, the TikTok confirmation now starts at that slot, not at "Post now".
- Connecting TikTok also works when you start inside another app's browser.
- 1080p AI videos that arrive as 10-bit HEVC are saved as H.264, so X accepts them and every browser shows the picture.
- Post stats and replies take a TikTok or Pinterest post link, not only its id.
- A TikTok photo post shows as a carousel in Analytics, not as a video.

## [1.5.0] — 2026-12-22

### Changed
- The chat now runs on Gemini Helium, and Claude Sonnet 5.6 and Opus 5.6 replace 5.5 in the model menu, on API keys and on your own subscription.
- The YouTube icon in the app is never drawn under 12px tall, as YouTube's branding rules ask.

### Fixed
- A post the chat has just written and you ask to put on the calendar for a day now gets that day, also with no channel connected yet; it stays a draft until you publish or schedule it.
- The chat knows a message came from the Create image or Create video window, so notes pasted there make an image or a video, not a post.
- A caption the chat writes for a video it watched gives a reason to watch it instead of retelling it.
- Slides of a drawn carousel now follow the pictures and the look you asked for.
- Composer: clicking a problem opens what fixes it (the channel's settings or the media menu), a Discord server is named, and the scheduling message says when the post goes out. The publishing permission text now names Discord.
- With a single channel connected, an empty calendar no longer says that filters hide your posts.
- A channel connect that finished while the page was in the background is picked up when you return, and reloading a signed-out sign-in link's confirmation page no longer says the link is unavailable.

### Security
- Two libraries with published vulnerabilities are dealt with: orjson (one critical, one high, one medium, no fixed version) is removed and LiteLLM is updated to 1.101.6 (one high, in its proxy server, which Postory does not run). Updating fixes it.

## [1.4.0] — 2026-12-20

### Added
- The chat works on a post you already saved: attach a draft or scheduled post to a message (or paste its Postory
  link) and the assistant reads all of it and edits that same post. Every post menu and the post window have Copy link
  and Open in chat, and an open post window shows a change the chat made at once. The window's assistant offers to go
  on in the chat when an ask is beyond the post.
- An AI app (MCP 4.23.0) and the API can open a draft by its pasted link (`get_draft`, `GET /api/v1/drafts?link=`), and
  an AI app can look at a draft's photos and video frames (`get_draft_media`).

### Changed
- A post whose network answer was lost is never sent twice. X, Threads, Bluesky and LinkedIn are asked first whether
  the post is already there; Facebook, Instagram, Pinterest, Mastodon and Google Business recognise the first send.
  Telegram, Discord and TikTok cannot be asked, so such a failure now says "check the account before you publish it
  again", and the chat, MCP and API refuse to send it again unless you say so (`allow_republish`). A reconnect and the
  chat no longer re-send a failed post by themselves; the calendar's own Retry still does.
- A video made in parts keeps the same room at the joins: each later part starts from a still of part 1 (MCP 4.24.0).
- The GitHub button in the open-source dialog reads "Check it out on GitHub".

### Fixed
- The post window's assistant answers again when a Facebook channel is ticked; it used to say "Sorry, I couldn't do
  that just now".
- Archiving a post in the chat now moves its unscheduled draft to the Archive too.
- A chat opened while its first turn runs tells the calendar and other tabs what that turn changed.

## [1.3.0] — 2026-12-20

### Added
- An AI app with its own shell (Claude Code, Codex) can send a file from your computer to the media library and into a
  draft over MCP (`upload_media`, then `confirm_media_upload`); if its network blocks your storage, it shows the
  upload card instead.

### Fixed
- A video file with no video in it (text renamed to .mp4, a file cut short) is now refused at upload with a clear
  message; it used to be saved and then fail when published.
- A file you delete in a linked copy's media library is now deleted on Postory Cloud too; it used to stay there. A
  file deleted before the update stays on the cloud: delete it there.

## [1.2.0] — 2026-12-20

### Added
- A model you name or pick (text, image or video) stays your choice on every surface: the web app, the chat, MCP
  (`set_default_models`) and the API (`PATCH /generation-options/defaults`); a model named once in an AI app is
  remembered unless you say it is for that call only. Images now start on Nano Banana 3.
- Discord is a channel: connect a server through your own Discord app and bot, pick a text or announcement channel for
  each post; text, up to 10 images and videos, threads, a first comment, edit and delete. Self-host guide:
  docs/networks/discord.md; settings `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET`, `DISCORD_BOT_TOKEN` and
  `DISCORD_REDIRECT_URI`.

### Fixed
- The chat can read a Pinterest account's boards, make one, and edit a sent post again: the chat's worker holds no
  encryption key, so these calls failed there; they now go through the back end.
- Disconnecting or connecting a channel (X, Threads, LinkedIn, Bluesky) and saving a skill in Settings now update the
  lists already open at once, with no wait for the tab to regain focus.
- The `-sources` images of a release are built reliably: Alpine's build recipes and the cairo and pixman sources have
  a second address when the first does not answer.
- The repository's CLA check no longer fails on Dependabot's pull requests or when a pull request is closed; the
  workflows move to current action versions, and Dependabot's monthly updates come as one pull request.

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
