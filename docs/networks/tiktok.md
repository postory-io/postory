# TikTok

TikTok asks more of an app than most networks: its **App Review** before the app works outside a sandbox, then a
separate **audit** before anyone but the creator can see what it posts. Plan a few weeks for both.

**Before you start:** TikTok does not approve an app for private use. Its
[app review guidelines](https://developers.tiktok.com/doc/app-review-guidelines) say "Apps must not be for private or
personal use", and its [content sharing guidelines](https://developers.tiktok.com/doc/content-sharing-guidelines) call
a tool that uploads to your own or your team's accounts not acceptable. A server you run only for yourself is likely to
be refused, which leaves the sandbox and private posts.

1. At https://developers.tiktok.com create an app. Add the products **Login Kit** and **Content Posting API** (turn on
   **Direct Post**), and the scopes `user.info.basic`, `user.info.profile`, `user.info.stats`, `video.list`,
   `video.publish`, `video.upload`.
2. Set the redirect URI `<FRONTEND_URL>/accounts/tiktok/callback`, and your terms and privacy policy URLs.
3. **Verify your domain.** TikTok pulls every video and photo from this server
   (`<FRONTEND_URL>/api/posts/tiktok-media/…`), and only from a domain or URL prefix you have verified under the app's
   **URL properties**. A DNS record that verifies the whole domain is the simplest. So `FRONTEND_URL` must be a public
   https address on that domain.
4. **Try it in the sandbox.** Create a sandbox in the app's page, add your TikTok account as a target user (up to 10)
   and put the sandbox's keys in `.env`:

```
TIKTOK_USE_SANDBOX=true
TIKTOK_SANDBOX_CLIENT_KEY=
TIKTOK_SANDBOX_CLIENT_SECRET=
```

5. **Pass App Review** (below). Once TikTok sets the app **Live**, switch to its production keys:

```
TIKTOK_USE_SANDBOX=false
TIKTOK_CLIENT_KEY=
TIKTOK_CLIENT_SECRET=
```

6. **Apply for the audit** at https://developers.tiktok.com/application/content-posting-api to post publicly.

Optional: `TIKTOK_REDIRECT_URI`.

## App Review

It takes from several days to two weeks. What TikTok looks at:

- **A real website** that describes what you run, with its privacy policy and terms linked where a visitor sees them,
  not behind a sign-in. Adapt [../legal/privacy-template.md](../legal/privacy-template.md) and
  [../legal/terms-template.md](../legal/terms-template.md).
- **Your own name and icon**: no social network's name in the app's name, an icon of 1024 × 1024 px under 5 MB.
- **A demo video** (MP4 or MOV, up to 5 files of 50 MB each) recorded on your real site, with its address in view and on
  the same domain as the app's website. Show every scope you ask for in use: connecting the account, its name,
  picture and numbers in Channels, its videos in Analytics, a post confirmed and sent, and one sent to the TikTok
  inbox as a draft.
- **Only what you use**: a sentence for each product and scope that says what your copy does with it.

## The audit for public posts

Until TikTok audits the app:

- every post is private (`SELF_ONLY`), and the TikTok account must be set to private when you post;
- at most 5 accounts can post in 24 hours;
- posts made before the audit stay private after it.

The form asks how you use the Content Posting API and for a video of the whole path to a post. It must show the
post's TikTok settings with the creator's name, the choice of who can see the post with nothing chosen beforehand, the switches
for comments, duet and stitch, the branded content choice and the music consent. Postory's settings have them all.
TikTok says the audit takes 2 to 4 weeks.

## What to know

- **You choose who can see a post.** TikTok requires the creator to pick this, and comments, duet and stitch,
  themselves, so nothing is picked for you the first time. The choices are in the post's TikTok settings; an AI app,
  the API or a workflow sets them too. The next post starts with the account's last choice.
- TikTok cannot be used through Postory Cloud from a linked copy: it needs your own app.
- One video (up to 10 minutes and 4 GB, 23 to 60 fps, 360 to 4096 px a side) or 1 to 35 photos (JPEG, PNG or WebP, up
  to 20 MB each). Captions: 2,200 characters.
- Instead of posting at once, a post can go to your TikTok inbox as a draft, to be finished in the TikTok app.
- Comments, replies and alt text are not available for TikTok.
