# Self-hosting Postory

[Overview](README.md) · [Your own keys](#your-own-keys) · [Cloud link](#linked-to-postory-cloud) · [Accounts](#people) · [Backups](#back-up) · [Updates](#update)

## Quick start

You need Docker with Compose and `openssl`. A server with 2 CPUs, 4 GB of memory and 10 GB of disk is enough: running,
Postory takes about 1.8 GB of memory and its images about 3.3 GB of disk (2.3 GB more for your own subscriptions'
bridge).

On a fresh Debian or Ubuntu server, one command checks for Docker, puts the code in `./postory` and runs `setup.sh`
([install.sh](install.sh); it installs nothing itself and says what is missing):

```sh
curl -fsSL https://raw.githubusercontent.com/postory-io/postory/main/install.sh | sh -s -- https://postory.example.com
cd postory && docker compose up -d
```

To run Postory locally, clone the repository and start it with Docker Compose.

```sh
git clone https://github.com/postory-io/postory.git && cd postory
./setup.sh
docker compose up -d
```

The default address is `http://localhost:3000`. If that port is in use, replace `./setup.sh` with
`./setup.sh http://localhost:3100`. For a public server, use `./setup.sh https://postory.example.com` with your own
domain pointing at the server and ports 80 and 443 open.

`docker compose up -d` takes the images published for each release (`POSTORY_VERSION` in `.env` picks one; `latest`
by default); one it cannot pull (`denied` or `not found`: that version is not published) it builds from this
checkout instead, which takes a while the first time. To build them from this checkout on purpose: `docker compose
build`, then `docker compose up -d`. The bridge for your own Claude, ChatGPT, Grok or Gemini subscription is always
built here, since it carries those vendors' own command-line tools: [local_ai/README.md](local_ai/README.md).

Open the address `setup.sh` printed and make the first account with the setup code it printed. That account is the
owner's and the only admin. The code works once; it stays in `.env` as `OWNER_CODE`.

On the first install `setup.sh` also asks for a Postory Cloud key (below); press Enter to skip it.

Everything else is in `.env`, each line explained there. After any change: `./setup.sh`, then `docker compose up -d`.

## Three ways to run it

| | Your own keys | Linked to Postory Cloud | A mix |
|---|---|---|---|
| Social networks | an app you register at each network | channels connected on Postory Cloud, which publishes them | your apps where you have them, Postory Cloud for the rest (TikTok always needs your own app) |
| AI | your OpenRouter key (or others, or your own subscription) | your Postory Cloud plan's credits | your keys first, the cloud's credits for what they do not cover |
| Cost | what the networks and AI providers charge you | a Postory Cloud plan | both, as you use them |

### Your own keys

- **AI**: one OpenRouter key (`OPENROUTER_API_KEY`) runs the chat, posts, pictures, videos and the search in your
  own posts; without it, a Postory Cloud link, a subscription or Ollama, the AI is off. Or use your own Claude,
  ChatGPT, Grok or Gemini subscription: [local_ai/README.md](local_ai/README.md). Each other key turns on one thing
  more; none is needed, and a Postory Cloud link (below) covers fal.ai and Exa too:

  | Key in `.env` | What it turns on | Without it |
  |---|---|---|
  | `FAL_KEY` ([fal.ai](https://fal.ai)) | two video tools: Kling 4 Flash Edit (swap a person or thing in a clip for the one in your photo) and the cheaper video upscaler | those two are unavailable; every other video tool works |
  | `EXA_AI_API_KEY` ([exa.ai](https://exa.ai)) | the Postory Agent searches the web | it reads only the pages you link |
  | `GEMINI_API_KEY` | Gemini straight from Google, before OpenRouter | it goes through OpenRouter |

  Voices for videos come from ElevenLabs or MiniMax, which each person connects under Settings → Connectors with
  their own account.
- **Networks**: Bluesky and Mastodon work at once. For each other network register an app in its developer portal and
  put its keys in `.env`: [docs/networks/](docs/networks/README.md) walks through each one. A network with no keys of
  yours shows greyed in Channels when Postory Cloud can connect it for you (below). Instagram, Facebook, Threads, TikTok,
  Telegram and Pinterest's image Pins fetch your files or call you back, so they need a public https address. An app a network has
  not reviewed yet usually works for your own accounts only.
- **Email**: any SMTP server (`MAIL_SERVER` and the lines below it): port 587 with `MAIL_STARTTLS=true`, or 465 with
  `MAIL_SSL_TLS=true`. Without one nothing is sent: accounts work at once, and their addresses stay unconfirmed.
- **Files**: kept in the bundled store; your own S3 or R2 bucket works instead.

### Linked to Postory Cloud

Registering an app with every network takes days, and some review it for weeks. Instead, link this copy to an account
on [Postory Cloud](https://postory.io): you connect your channels there, Postory Cloud publishes what this server
schedules, and the AI works without keys of your own. **It needs a Postory Cloud plan or its 7-day free trial**:
[postory.io/pricing](https://postory.io/pricing).

The networks you have no app for show greyed in Channels: "Connect through Postory Cloud". To link:

1. On Postory Cloud, make a key in Settings → API keys → "Your own copy of Postory".
2. Here, paste it in Settings → Postory Cloud, or give it to `setup.sh` when it asks on the first install (it goes into
   `.env` as `POSTORY_CLOUD_KEY`). While the key is in `.env`, the link is the server's and Settings cannot change it.

Linking tells Postory Cloud this server's address and version.

Then:

- **Channels** you connect on Postory Cloud show up here, and posts you plan here are published from there.
- **AI** runs on that account's credits whenever you have not set a key of your own for it.
- **Posts, drafts, media, folders, labels and skills** stay the same in both places while **Keep posts and media the
  same in both places** is on (it starts on for an account that holds no posts or media yet; otherwise turn it on in
  Settings → Postory Cloud). A change on either side reaches the other within a minute or two. When both sides change one post at once, the later edit wins and the other is kept
  as a separate draft.

For **publishing and media storage with your own AI**, open Settings → Postory Cloud. Turn off **Use AI from
Postory Cloud** and turn on **Keep posts and media the same in both places**. This syncs drafts, posts, media,
folders, labels and skills together. For publishing alone, turn off both switches. Only posts for channels
connected through Postory Cloud go there.

Each account here links its own Postory Cloud account and publishes to that account's channels. With
`POSTORY_CLOUD_KEY` in `.env`, only the owner is linked and nobody can link by hand. AI from Postory Cloud comes from
the owner's link alone and serves every account here, but never while `REGISTRATION_ENABLED=true`, so strangers who
sign up cannot spend the owner's credits. When the plan or trial ends, publishing through the cloud and its AI stop
until it is renewed; everything already here stays.

**A new owner takes the link.** When the server gets a new owner (`app.accounts owner`, below) while it is linked by
`POSTORY_CLOUD_KEY` in `.env`, the link moves to the new owner within minutes: that cloud account's channels and AI,
and its synced posts and media, which come into the new owner's account (at once if it holds no posts or media yet,
otherwise once they turn content sync on). What the former owner already has here stays in their account. If that is
not what you want, remove the key from `.env` and run `docker compose up -d` first.

## Connect AI apps and automations

- **MCP** (ChatGPT, Claude, Cursor, any MCP client): the address is `<FRONTEND_URL>/mcp`; Settings → AI agents shows
  each app's steps. ChatGPT and Claude.ai reach it from their own servers, so they need a public https address;
  a client on your own computer (Claude Code, Cursor) also works with `http://localhost`. A client that cannot sign
  in through the browser sends an API key instead: `Authorization: Bearer pst_…`.
- **REST API and webhooks**: make a key in Settings → API keys; the reference is at `<FRONTEND_URL>/docs/api`.
- **n8n**: install the Postory node (`n8n-nodes-postory`) and set its credential's base URL to your `FRONTEND_URL`.

## People

`REGISTRATION_ENABLED=true` lets anyone who opens the page make an account; `false` (the default) lets in nobody new
after the owner. To let someone in: set it to `true`, run `docker compose up -d`, let them sign up, then set it back
to `false` and run `docker compose up -d` again. While it is `true`, AI from Postory Cloud is off.

A few things can only be done on the server itself:

```sh
docker compose exec back python -m app.accounts reset-password you@example.com   # prints a new password, ends every sign-in
docker compose exec back python -m app.accounts confirm you@example.com          # marks this address as confirmed
docker compose exec back python -m app.accounts owner you@example.com            # hands the server to this account
```

Handing the server to a new owner takes admin from the former one and signs out the AI subscriptions signed in here.

An unconfirmed address unlocks nothing: neither a password-reset email nor signing in with Google or X with the same
address reaches that account. Once you set up email, confirm your own address with the second command.

Whoever runs the server can read everything stored on it, other accounts' posts and chats with the Postory Agent
included. Tell the people you invite.

Every account here is a full one of its own. Team features — roles, client workspaces, approvals inside a team,
white label and single sign-on — are not in the open edition. A link that lets a client comment on and approve a post
is in it.

## Behind your own proxy

Set `BEHIND_PROXY=true` in `.env` and run `./setup.sh` again. Postory then listens on `127.0.0.1:8080` (another
address: `PROXY_LISTEN`, before `./setup.sh`). Send the site's traffic there with the `Host`, `X-Forwarded-For` and
`X-Forwarded-Proto` headers, allow requests up to 110 MB, and do not buffer responses (the chat streams). A proxy on
this machine is trusted as it is. A proxy on another machine needs `PROXY_LISTEN` set to an address it can reach
(e.g. `10.0.0.2:8080`) and must be listed in `TRUSTED_PROXIES`, or every visitor appears to come from one address.

On Coolify or Dokploy, their proxy takes the place of this one's https: [docs/deploy/coolify.md](docs/deploy/coolify.md),
[docs/deploy/dokploy.md](docs/deploy/dokploy.md).

## Install count

Once a week this server tells Postory Cloud that it runs, so we know how many copies there are. It sends five things:
a random id (made from this server's own secret, with no way back to it), the version, the edition (`open`), whether
it is linked to Postory Cloud, and a rough count of its accounts (0, 1, 2-5, 6-20, 21+). No address, email, domain,
name or content is sent, and Postory Cloud keeps no sender address. Once an hour it also asks Postory Cloud, with an
empty request, which networks it could connect for people here, to show them greyed in Channels. To turn both off,
put `POSTORY_TELEMETRY=off` in `.env` and run `docker compose up -d`: the server then calls Postory Cloud only when
someone here links it or uses the link.

## Back up

```sh
./backup.sh                      # into backups/<date>: the database, the files, the AI subscriptions' sign-ins, the certificates, .env
./restore.sh backups/<date>      # puts it back, here or on a new server (it replaces what is here)
```

Keep the folder on another machine too. It holds `.env`: without its `TOKEN_ENCRYPTION_KEY` every connected account
has to be connected again.

## Update

Back up first, check out the new release (`git fetch --tags && git checkout v1.1.0`; if `.env` pins
`POSTORY_VERSION`, set it to the same number), then `./setup.sh`, `docker compose pull`, `docker compose up -d` and
`docker compose restart proxy`; the database is brought up to date before the app starts.
Step by step, and what to do when a release says more: [docs/updating.md](docs/updating.md). What changed in each
release: [CHANGELOG.md](CHANGELOG.md).

## When something does not work

`docker compose ps` shows what is not running, `docker compose logs back worker agent-worker` why. Still stuck? Ask in
[Discussions](https://github.com/postory-io/postory/discussions), or open an
[issue](https://github.com/postory-io/postory/issues) with what you did, what you expected and the logs.

To stop it: `docker compose down` (your data stays). To remove it: `docker compose down -v` deletes the data too,
then delete the images (`docker image ls`) and this folder.

## Screenshots and demos

![The Postory Agent writes a post with an image and schedules it on Bluesky and Mastodon](docs/images/demo.gif)

| | |
|---|---|
| ![The Postory Agent planning a week of posts](docs/images/agent.webp) | ![The composer with its AI assistant and the Bluesky preview](docs/images/composer.webp) |
| **The Postory Agent** plans a week, writes the posts, draws the image and schedules them. | **The composer**: every network's version and preview, with an AI assistant beside it. |
| ![The calendar, week view](docs/images/calendar.webp) | ![The media library with AI images](docs/images/media.webp) |
| **The calendar**: what goes out when, from the agent, the API or by hand. | **Media**: uploads, folders and the images the AI made. |
| ![Connected Bluesky and Mastodon channels](docs/images/channels.webp) | ![Writing a post by hand, the AI assistant and the calendar](docs/images/composer-calendar.webp) |
| **Channels**: Bluesky and Mastodon at once, the other networks on your own keys or through Postory Cloud. | **By hand**: write, let the assistant fix it, schedule. |

From ChatGPT, Claude or any AI app connected to your server's MCP address:

| | |
|---|---|
| ![ChatGPT schedules three posts through Postory](docs/images/chatgpt-posts.webp) | ![ChatGPT makes four images into the Postory media library](docs/images/chatgpt-images.webp) |
