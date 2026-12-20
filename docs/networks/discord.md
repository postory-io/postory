# Discord

Postory posts to a Discord server through a bot of yours. Anyone with a Discord account can make one, with no review.

1. At https://discord.com/developers/applications press **New Application** and name it: its name and icon are what
   people see beside each message.
2. Under **OAuth2** add the redirect `<FRONTEND_URL>/accounts/discord/callback`, and copy the client id and the client
   secret into `.env`. Under **Bot** press **Reset Token** and copy the token:

```
DISCORD_CLIENT_ID=
DISCORD_CLIENT_SECRET=
DISCORD_BOT_TOKEN=
```

3. Restart: `docker compose up -d`.

Optional: `DISCORD_REDIRECT_URI`.

Leave every switch under **Privileged Gateway Intents** off, and **Requires OAuth2 Code Grant** too: Postory needs none.

## What to know

- To connect, a person picks a server they may manage (Discord's *Manage Server* permission) and approves the bot. It
  asks to view channels, send messages, embed links, attach files and read message history (a thread's next part is a
  reply to the one before).
- Each post names its channel: a text or an announcement channel the bot may post in. For a private channel, give the bot
  access to it in Discord first.
- Posts show from the bot. A message holds 2,000 characters and up to 10 files, 20 MB each and 24 MB together.
- Files are uploaded by this server, so it needs no public address.
- To let people outside your team connect their servers, turn **Public Bot** on. Past 100 servers Discord asks the app's
  owner to verify who they are.
- A bot cannot see how many people read a message, so Discord has no Analytics in Postory.
