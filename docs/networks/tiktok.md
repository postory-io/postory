# TikTok (still being finished)

The TikTok code is in this repository but has not been proven end to end on a live account yet. It also cannot be
used through Postory Cloud: TikTok asks each post's creator to confirm it on the page of the app that sends it.

1. At https://developers.tiktok.com create an app. Add the products **Login Kit** and **Content Posting API** (turn on
   **Direct Post**), and the scopes `user.info.basic`, `user.info.profile`, `user.info.stats`, `video.list`,
   `video.publish`, `video.upload`.
2. Set the redirect URI `<FRONTEND_URL>/accounts/tiktok/callback`, and your terms and privacy policy URLs.
3. **Verify your domain.** TikTok pulls every video and photo from this server
   (`<FRONTEND_URL>/api/posts/tiktok-media/…`), and it pulls only from URL prefixes you have verified under the app's
   **URL properties**. So `FRONTEND_URL` must be public https and verified there.
4. Put the keys in `.env`:

```
TIKTOK_USE_SANDBOX=false
TIKTOK_CLIENT_KEY=
TIKTOK_CLIENT_SECRET=
```

To try the app's sandbox first: `TIKTOK_USE_SANDBOX=true` with `TIKTOK_SANDBOX_CLIENT_KEY` and
`TIKTOK_SANDBOX_CLIENT_SECRET` from the sandbox, where only its target users can connect. Optional:
`TIKTOK_REDIRECT_URI`.

## What to know

- **Until TikTok audits the app, every post is private** (`SELF_ONLY`): only its creator sees it, and the TikTok
  account itself must be set to private. Public posting needs TikTok's audit of the Content Posting API.
- The composer shows TikTok's own options for each post (who can see it, comments, duet, stitch, branded content), as
  TikTok requires, and the creator confirms each one.
