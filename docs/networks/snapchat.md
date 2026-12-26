# Snapchat (still being finished)

The code is in this repository but has not been proven on a live account yet. It posts to a person's own **Public
Profile**: a Spotlight (one MP4 of 5 seconds to 5 minutes, text up to 160 characters), a Story or a Saved Story (one
photo or MP4).

1. In Snap's [Ads Manager](https://ads.snapchat.com) open **Business Dashboard → Business Details** as an
   organization admin and add an **OAuth App**. An app made in Snap's Developer Portal does not work with this API.
2. Give it the redirect URI `<FRONTEND_URL>/accounts/snapchat/callback`, then put its client id and secret in `.env`
   (Snap shows the secret once):

```
SNAPCHAT_CLIENT_ID=
SNAPCHAT_CLIENT_SECRET=
```

3. Ask Snap to allowlist the client id for the **Public Profile API**
   ([its docs](https://developers.snap.com/marketing-api/Public-Profile-API/Introduction)). Until Snap does, every call
   is refused. Never send Snap the client secret.

Optional: `SNAPCHAT_REDIRECT_URI`.

## What to know

- Scope: `snapchat-profile-api`.
- The account needs a Public Profile; make one in the Snapchat app first.
- Files are uploaded to Snapchat from this server, encrypted, so no public https address is needed for them.
- Snapchat takes a link only on a vertical 9:16 video.
- A Spotlight or a Saved Story can be deleted from Postory; a Story cannot (the API has no call for it).
- No archive or analytics yet.
