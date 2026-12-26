# Connecting social networks

Postory publishes through an app you register with each network. A network whose keys are missing from `.env` cannot
be connected with your own app; when Postory Cloud can connect it for you, Channels shows it greyed as "Connect
through Postory Cloud". After you add or change keys: `docker compose up -d`.

Prefer not to register apps? Link this copy to Postory Cloud and publish through its apps instead ([SELF_HOSTING.md → Linked to Postory Cloud](../../SELF_HOSTING.md#linked-to-postory-cloud)).
Each network can be set either way: your own app where you have one, Postory Cloud for the rest.
TikTok is the exception: it always needs your own app ([tiktok.md](tiktok.md)).

| Network | Needs an app | Needs a public https address | Guide |
|---|---|---|---|
| Bluesky | no | no on `http://localhost`; any other address needs https | [bluesky.md](bluesky.md) |
| Mastodon | no (registered on each server by itself) | no | [mastodon.md](mastodon.md) |
| Telegram | a bot from @BotFather | yes | [telegram.md](telegram.md) |
| Discord | a bot from Discord's developer portal | no | [discord.md](discord.md) |
| X | yes | no | [x.md](x.md) |
| LinkedIn (personal profile) | yes | no | [linkedin.md](linkedin.md) |
| Threads | yes (Meta) | yes | [threads.md](threads.md) |
| Facebook Pages | yes (Meta) | yes | [facebook.md](facebook.md) |
| Instagram (Business or Creator) | yes (Meta) | yes | [instagram.md](instagram.md) |
| TikTok | yes, reviewed by TikTok | yes, on a domain you verify | [tiktok.md](tiktok.md) |
| YouTube | yes (Google Cloud) | no | [youtube.md](youtube.md) |
| Pinterest | yes | for image Pins (Pinterest fetches the image) | [pinterest.md](pinterest.md) |

Still being finished (the code is in this repository, but it has not been proven on a live account yet; expect
rough edges): [Google Business Profile](google-business.md) and [Snapchat](snapchat.md). Each appears in Channels as
soon as its keys are in `.env`.

## The callback address

Every app asks where to send people back after they approve it. Postory builds each address from `FRONTEND_URL`:

```
<FRONTEND_URL>/accounts/<network>/callback
```

for example `https://postory.example.com/accounts/linkedin/callback`. Register exactly that, with no trailing slash.
To use a different address, set the network's `*_REDIRECT_URI` variable (each guide names it); you rarely need to.

## What every network asks of you

- **A privacy policy and terms of service URL.** Meta, Google, X, TikTok and Pinterest ask for them when you create
  or publish an app. A self-hosted copy has none of its own: adapt [../legal/privacy-template.md](../legal/privacy-template.md)
  and [../legal/terms-template.md](../legal/terms-template.md), publish them anywhere public (your website, a
  GitHub page), and give those addresses.
- **Your own accounts first.** An app a network has not reviewed works for its owner and the people you add as
  testers. That is enough to run Postory for yourself or a small team, though TikTok and Pinterest
  keep such an app's posts private. To let anyone connect, the network reviews the app; each guide says what that
  review asks for.
- **An app icon** (most portals): use your own, not Postory's logo ([TRADEMARKS.md](../../TRADEMARKS.md)).

## Signing in with Google or X

Separate from connecting a channel:

- **Google:** in the Google Cloud console make an OAuth client of type "Web application", add
  `<FRONTEND_URL>/auth/google/callback` to its authorized redirect URIs and `FRONTEND_URL` to its JavaScript origins,
  and set `GOOGLE_OAUTH_CLIENT_ID` and `GOOGLE_OAUTH_CLIENT_SECRET`, then `docker compose up -d`.
- **X:** uses the X app of [x.md](x.md); add `<FRONTEND_URL>/auth/x/callback` as a second callback URL there.
