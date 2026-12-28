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

## [1.10.0] — 2026-12-28

### Added
- Instagram with a new Meta app: the new setting `INSTAGRAM_CONFIG_ID` (Meta's Unified login), beside `META_APP_ID` and `META_APP_SECRET`, connects it; [docs/networks/instagram.md](docs/networks/instagram.md) says how. Copies that already have `INSTAGRAM_APP_ID` need no change.
- Delete a published Threads post from Postory, on any account. A Threads account connected earlier offers Reconnect to allow it.
- Your own video cover on Instagram reels, Pinterest, Facebook, LinkedIn, Telegram and Mastodon, from the composer, the chat, MCP or the API.
- Ask for posts for all your social accounts at once: one post per kind of network, one shared text or one adapted to each, for up to 10 accounts in a chat (was 5).
- "Copy this video" in the chat or over MCP copies the video itself, with another character or other details; without the original as a reference it takes stills of its key moments.
- A video's card in the chat shows what it is made from (clips, photos, elements, voices) and lets you change it, the prompt and the settings before and after the video is made.
- A Discord link in the account menu to ask for help.

### Changed
- Connecting Threads now always asks for `threads_delete`: if you left it out of your Meta app, add it, as [docs/networks/threads.md](docs/networks/threads.md) lists, or the connect fails.
- A character made from a person's photo keeps that very face; only "similar" or "someone new" draws a fresh one from words.
- The chat's video guide makes one take by default and suggests shorter joined parts only when a take breaks.
- AI apps reach every tool of a large connector, and `list_tool_connectors` answers tool counts, with the tools themselves for one `connection_id` (MCP 5.3.1).
- The TikTok guide says up front that TikTok approves no app made for private use, and the Instagram, Threads and self-hosting guides are brought up to date.

### Fixed
- HeyGen avatar videos can be made from the chat, and connected files keep a meaningful name.
- The chat: comment replies come in your language, a small change keeps the other drafts, buttons answer in the chat's language, a fact check no longer drops a post's opening or a carousel's cover, and "on Grok Imagine Lite" uses Lite while a Grok subscription is on.
- AI apps and the API: an empty queue says when dated drafts wait unscheduled, a refused paid start keeps your confirmation, and the approval setting's description no longer says it covers scheduled posts.
- A post's first comment no longer blocks TikTok and YouTube in the composer, and the channel cards' media limits show photos again.
- Uploading the same large video twice at once no longer fails one of them, and the scheduler process stops cleanly during a restart.
- Going back to 1.8.0 or older on Alpine or another BusyBox system: [docs/updating.md](docs/updating.md) says which `restore.sh` to use.

### Security
- Two code-scanning alerts in development-only scripts (the translation check and the test settings) are fixed; a running server was not exposed.

## [1.9.0] — 2026-12-26

### Added
- Gemini 4 Hydrogen and ChatGPT 6.1 Terra join the models.
- Snapchat, still being finished: Stories, Saved Stories and Spotlights to your own Public Profile, with your own Snap app ([docs/networks/snapchat.md](docs/networks/snapchat.md)).
- Comment under a post that is already published, at once or up to two hours later, from the app, the chat, MCP, the API or the n8n node.
- Stop a "Publish now" that is still waiting (a delayed thread part, a YouTube or Snapchat upload not sent yet) from the app, the chat, MCP or the API.
- Social Scraper is the first connector in the catalog, to read social media from the chat; a connector's own cards (player, subtitles, posts) show in the chat.
- Send a post again to a channel it already went to; a line warns it will be there twice.

### Changed
- The model you pick in the chat now runs the whole conversation, not only the post writing, at medium effort. With nothing picked it is Claude Sonnet 5.6 when Claude is available, else Gemini 4 Hydrogen; a failed call falls back to Sonnet, Hydrogen or Terra, and a long chat is summarized by a cheap model. Grok runs at low effort.
- With a ChatGPT, Claude, Gemini or Grok subscription the picked model runs the chat too. Rebuild the AI bridge when you update (`docker compose build ai-bridge`, the usual step in [docs/updating.md](docs/updating.md); for the development bridge, `docker compose -f local_ai/compose.yml up -d --build`): an older bridge cannot run Claude Opus.
- AI apps and the API do what you ask without a second yes: `POST /api/v1/posts` with mode `now` publishes in that call (`confirm: false` only previews). "Manually approve publishing in Postory" still holds a publish for your click.
- TikTok is set up in the composer like other networks and remembers your last choice; the separate confirmation page is gone.
- No hourly limit on starting AI videos; Seedance 2.6 Flash replaces Seedance 2.5 Draft.
- Every page fits phones and tablets better, with larger touch targets and keyboard-safe layouts.
- A frame cut from a video is temporary unless you ask to keep it.
- Ollama models stay in memory as long as your Ollama server decides (5 minutes by default); set `OLLAMA_KEEP_ALIVE` for longer.

### Fixed
- `./restore.sh` no longer refuses a good backup on Alpine and other BusyBox servers, and restoring under a new `.env` no longer leaves the app unable to reach the database.
- Publishing: no second Discord post after a worker dies, no publish with a removed file, a refused "Publish now" keeps the schedule, repeats keep their local hour over a clock change and say when they stop, and Duplicate keeps the first comment, waits and Auto-plug.
- The chat: "undo", "retry" and edits of several posts or accounts change only what you meant, a message that could not be sent comes back to the box, and drawn backgrounds look like the ready-made ones.
- Channels: reconnecting, TikTok, Pinterest, Mastodon, X and Bluesky video and connect problems, and failed loads that now say so and offer Retry.
- Media: an AI image or video whose start got no answer is not made and charged twice by your provider, and uploads say why they cannot be used yet.
- Stability: several actions that could freeze the API or chat worker under load no longer do, and deleting an account also revokes its connectors' access.
- Many smaller fixes in the calendar, composer, keyboard use and Arabic and Hebrew layouts.

## [1.8.0] — 2026-12-24

### Added
- Gemini Helium is in the model picker, a fast and balanced writing model, and ChatGPT 6.3 Astra takes the place of 6.2 Sol (saved picks move to it). With no Anthropic key, chats where nobody picked a model now use Gemini Helium.
- Grok Bot and Cursor can sign in to your server as AI apps: their two app addresses are now accepted.

### Changed
- "Publish it" in the chat publishes at once, with no second confirmation card, and Publish now on a post card asks once in a dialog that lists the accounts. A turn that read outside text (a page, a search, a reply, a connector) still waits for your Approve.
- A text, a thought or a post idea sent to the Postory Agent with no request is written straight away: a finished post as one post, a rough idea as three.
- The web app build no longer compiles the translation files, which are now read as files.

### Fixed
- `POSTORY_TELEMETRY=off` now also stops the hourly check of which networks Postory Cloud could connect for you, as the docs promised: the server sends nothing on its own.
- Disconnect now says to remove Postory in your Threads, LinkedIn, Instagram, Facebook or Pinterest settings, as disconnecting cannot end its access there.
- A copy linked to Postory Cloud: one file that does not fit no longer stops the whole sync, a post that failed in your copy is no longer sent by the cloud at its old time, a new key takes over your queue, series and auto-plugs, and other sync and "Publish now" fixes.
- Publish now on one account's version tab publishes to that account alone.
- Continue in chat keeps a new post's video or files when it has no text yet, and the Create image and Create video window waits for a description.
- The post card and the panel bar in the chat fit a phone.
- Sign-in: a password reset link works in a browser that is already signed in, a sign-up confirmed in another browser is asked for a new password right there, and deleting your account ends on "Account deleted."
- A Threads or LinkedIn connection that the network refuses overnight now asks you to reconnect, and the Channels page reads your channels again when you return to its tab.
- The Gemini CLI setup steps say to run `/mcp auth postory`.
- TikTok docs: it always needs your own developer app, never Postory Cloud.
- `/health` answers on the public address, for an uptime check.

## [1.7.0] — 2026-12-23

### Added
- Put a picture on a background: from Media, a post or the chat, place a photo or screenshot on your own background or a ready-made one (or one made with AI), with margins, rounded corners and a shadow, and take it off later. The Postory Agent, AI apps, the API and the n8n node can do it too.
- Publish now works on a scheduled post and cancels its schedule by itself. It is also in the "⋯" menu of both list views and in the Month view.
- A post over one network's limit: the Postory Agent offers to split it into parts there or to shorten it.
- Instagram and Facebook post links work in post stats, the posts list and replies.

### Changed
- A published post stands on the calendar at the time it went out, and a post card names who wrote the post and how it repeats.
- Shared and review pages show a post as its network will, and an approval goes out of date when a network setting changes.
- Disconnect says what is deleted and what stays, and Analytics, Channel data, the Agent and AI apps no longer show a number that was never read as a measured one.
- A post language named in your writing instructions now wins over the language you typed the message in.
- AI apps and the API are told when drafts wait outside the calendar dates they asked for.
- The API reference shows whole answers, the publish limit and where an idempotency key works, with media.example.com in place of our media address.
- A new copy sends its install count a few minutes after it starts instead of an hour later.
- The README says what to run when port 3000 is taken.

### Fixed
- Cleaning up old media no longer removes the files of archived drafts after 30 days: they are kept like a draft's files, so a restored post is whole. Update soon if you use the archive; files already removed do not come back.
- Calendar and composer: an autosave never moves a post back, text typed after adding a file is saved, a repeat left by a cancelled schedule can be turned off, clearing the archive spares a post you have just restored, a list that did not load offers Retry, and many fixes on phones and tablets.
- AI video and images: a lost answer no longer starts a video twice, a video is followed after its window closes, the chosen resolution is kept, and an image drawn by the Postory Agent uses the picture of the @element you name.
- Channels: Mastodon counts a post the way your server does, Discord's files are counted together, profile pictures stay fresh for everyone who uses the copy, and a channel with no handle shows its name.
- AI apps, webhooks and feeds: an edited draft answers at once that it changed, a webhook turned off says why, and a mistyped feed or webhook address is explained instead of failing.
- Media and the chat: clearer upload results and folder search, forms ask before dropping what you typed, and layout fixes in the chat, Media and channel pages.
- Arabic, Hebrew and other languages: text direction, @handles, plurals and missing translations.

### Security
- es-toolkit, a library the Analytics charts depend on, is updated to 1.54.0. Older versions have a known flaw (GHSA-mc5p-3gj7-h877) in a function that the charts do not call; updating removes it.
- parse5, used only by the web app's tests, is updated to 8.1.1 (GHSA-wp8c-jm64-5g84).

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
