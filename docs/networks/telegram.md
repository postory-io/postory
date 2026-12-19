# Telegram

Postory posts to Telegram channels and groups through one bot of yours, and the same bot can send its owners'
notifications.

1. In Telegram open [@BotFather](https://t.me/BotFather), send `/newbot`, pick a name and a username, and copy the
   token it gives you into `.env`:

```
POSTORY_TELEGRAM_BOT_TOKEN=
```

2. Restart (`docker compose up -d`). At start the back end registers its webhook with Telegram at
   `<FRONTEND_URL>/api/telegram/webhook/<secret path>`; `setup.sh` already wrote the two secrets it uses
   (`POSTORY_TELEGRAM_WEBHOOK_PATH`, `POSTORY_TELEGRAM_WEBHOOK_SECRET`).

## What to know

- **Telegram must reach this server**: `FRONTEND_URL` has to be public https on port 443, 80, 88 or 8443. On
  `localhost` the bot cannot receive anything.
- To connect a channel or group, a person follows the link Postory shows, which adds the bot as an admin allowed to
  post messages. In a channel a post shows as the channel; in a group, as the bot.
- A bot cannot read a chat's history or a post's views, so Telegram has no Analytics in Postory.
- One bot serves one Postory server. Do not reuse a bot that another program already runs on a webhook.
