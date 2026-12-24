<p align="center">
  <a href="docs/networks/README.md"><img src="docs/images/networks.svg" width="708" alt="Postory supports Instagram, TikTok, YouTube, X, LinkedIn, Bluesky, Threads, Facebook Pages, Pinterest, Telegram, Mastodon and Discord"></a>
</p>

<h1 align="center">Run your social media with AI</h1>

<p align="center">
  <strong>Postory is an open-source AI social media scheduler.</strong><br>
  Create posts, photos and short videos in ChatGPT, Claude or the Postory Agent.<br>
  Schedule everything on one calendar.
</p>

<p align="center">
  <strong><a href="#quick-start">Self-host for free</a> &nbsp; · &nbsp; <a href="https://postory.io">Try Postory Cloud</a></strong>
</p>

<p align="center">
  <a href="https://github.com/postory-io/postory/actions/workflows/ci.yml"><img src="https://github.com/postory-io/postory/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/postory-io/postory/releases/latest"><img src="https://img.shields.io/github/v/release/postory-io/postory?label=release" alt="Latest release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0-blue" alt="AGPL-3.0"></a>
  <a href="https://github.com/postory-io/postory/discussions"><img src="https://img.shields.io/github/discussions/postory-io/postory" alt="Discussions"></a>
  <a href="https://discord.gg/Yge4cR7Ser"><img src="https://img.shields.io/badge/chat-Discord-5865F2" alt="Discord"></a>
</p>

![ChatGPT, Claude and the Postory Agent schedule travel posts on the same calendar](docs/images/scheduler-agentic.webp)

## Bring your own AI

<img src="docs/images/ai.svg" width="340" alt="Claude Code, Codex, Grok Bot, Muse, Google Antigravity and Ollama">

- **API keys.** One [OpenRouter key](SELF_HOSTING.md#your-own-keys) covers chat, writing, images and video. You can also use a Gemini key directly.
- **Subscriptions.** Use [your existing plan](local_ai/README.md) through Claude Code, Codex, Google Antigravity or Grok Build. Grok can generate video, too.
- **Local models.** Run open-source models with [Ollama](local_ai/README.md#ollama-models-you-run-yourself) for chat, writing and editing.

> [!WARNING]
> Using a subscription outside the provider's own apps may go against its terms, and your account could be suspended or banned. Check your provider's current rules first. If in doubt, use an API key or a local model.

**Use Cloud just for publishing and storage.** [Link your Postory account](SELF_HOSTING.md#linked-to-postory-cloud), keep your own AI and publish through the channels you’ve already connected. Sync posts, drafts and media for storage in both places.

## Schedule by agent or by hand

Every agent and every post on one calendar, out on time to every network. Posting slots, a queue and drag and drop, with or without AI.

![A week on Postory's calendar filling up: ChatGPT plans the posts, Claude fills the gaps, n8n adds one from a new article, one is dragged to Saturday by hand, then all of them go out on time](docs/images/schedule-week.webp)

## Create standout AI videos and images for your social media

Give the AI a product shot and a creator reference. Generate a vertical ad, watch it in chat and use it in a Reel or Short. You can also make product photos and carousels.

![Claude uses product and creator references to generate a skincare video with Postory](docs/images/ai-videos.webp)

## Add Postory to your pipeline

Connect an AI agent over [MCP](https://postory.io/features/mcp) at `https://your-domain.example/mcp`. Or use [n8n](https://postory.io/integrations/n8n), the REST API (its reference is at `/docs/api` on your server) and webhooks to schedule posts and track delivery. [How to connect them](SELF_HOSTING.md#connect-ai-apps-and-automations).

![An n8n workflow reads a sheet, schedules posts in Postory and marks the rows as scheduled](docs/images/way-workflow.webp)

## Quick start

With Docker Compose and OpenSSL installed, run these commands locally.

```sh
git clone https://github.com/postory-io/postory.git
cd postory
./setup.sh
docker compose up -d
```

Press Enter to skip the optional Cloud key. Open [localhost:3000/register](http://localhost:3000/register) and enter the one-time owner code printed by `setup.sh`. Port 3000 already in use? Run `./setup.sh http://localhost:3300` instead and open that port.

[Self-hosting guide](SELF_HOSTING.md) · [Connect channels](docs/networks/README.md) · [Coolify](docs/deploy/coolify.md) · [Dokploy](docs/deploy/dokploy.md) · [Back up](SELF_HOSTING.md#back-up) · [Update](docs/updating.md)

**Install count.** Postory sends a [weekly install report](SELF_HOSTING.md#install-count) and checks hourly which networks Postory Cloud could connect for you. Set `POSTORY_TELEMETRY=off` in `.env` to turn both off.

## Get your social network keys

To publish through your own apps, create a developer app on each network, copy its keys into `.env` and run `docker compose up -d`. **For your own accounts you usually don't need to pass app review.**

- **X.** Create an app in the [developer console](https://console.x.com), copy its keys and start posting. There is no review, but X charges for API calls, so add credit first.
- **Instagram, Threads and Facebook.** Create a [Meta app](https://developers.facebook.com/apps), leave it in development mode and add your accounts as testers. They need a public https address.
- **TikTok.** Create an [app](https://developers.tiktok.com). Until TikTok reviews it, it works in a sandbox for up to 10 accounts you add, and posts stay private until a second audit. It needs a public https address.
- **LinkedIn.** Create an [app](https://www.linkedin.com/developers/apps) and add its sign-in and sharing products. Both are granted at once.
- **YouTube.** Create an OAuth client in [Google Cloud](https://console.cloud.google.com). You can connect without verification, past an "unverified app" warning.
- **Pinterest.** Create an [app](https://developers.pinterest.com/apps). Until Pinterest grants Standard access, only you can see the Pins it makes.
- **Telegram.** Create a bot with [@BotFather](https://t.me/BotFather). It needs a public https address.
- **Discord.** Create an [app with a bot](https://discord.com/developers/applications). There is no review.
- **Bluesky and Mastodon.** No keys needed.

Apart from TikTok, you need app review only to let other people connect their accounts. The [network guides](docs/networks/README.md) have every step, or [link Postory Cloud](SELF_HOSTING.md#linked-to-postory-cloud) and skip the keys.

## Help and contributing

Stuck on an install? Ask in [Discussions → Q&A](https://github.com/postory-io/postory/discussions/categories/q-a), or chat on [Discord](https://discord.gg/Yge4cR7Ser). Found a bug? Use the [bug form](https://github.com/postory-io/postory/issues/new/choose). Want to build something? Start with a [good first issue](https://github.com/postory-io/postory/labels/good%20first%20issue) or a [help wanted](https://github.com/postory-io/postory/labels/help%20wanted) task, and read [CONTRIBUTING.md](CONTRIBUTING.md). Translations, network guides and deploy guides are welcome. If Postory is useful to you, a star helps others find it.

---

[Discussions](https://github.com/postory-io/postory/discussions) · [Discord](https://discord.gg/Yge4cR7Ser) · [Issues](https://github.com/postory-io/postory/issues) · [Security](SECURITY.md) · [Contributing](CONTRIBUTING.md) · [Architecture](ARCHITECTURE.md) · [Changelog](CHANGELOG.md)

[AGPL-3.0-or-later](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md) · [Trademarks](TRADEMARKS.md)
