# Instagram

Postory publishes to Instagram **professional** accounts (Business or Creator). Meta has three ways to connect one:

| Way | For | Settings |
|---|---|---|
| **Unified login** | any Meta app, and the only way for one made recently | `META_APP_ID`, `META_APP_SECRET`, `INSTAGRAM_CONFIG_ID` |
| Instagram Login | a Meta app that already has an Instagram app ID | `INSTAGRAM_APP_ID`, `INSTAGRAM_APP_SECRET` |
| Through Facebook | the same app, for an account linked to a Facebook Page | the two above and the Meta app of [facebook.md](facebook.md) |

Start with Unified login. Meta no longer lets a new app set up Instagram Login
([its migration guide](https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/migration-guide)).
`META_APP_ID` alone does not show Instagram in Channels: it needs `INSTAGRAM_CONFIG_ID` or `INSTAGRAM_APP_ID` too. With
neither, you can [link this copy to Postory Cloud](../../SELF_HOSTING.md#linked-to-postory-cloud) and publish to
Instagram through its app.

Every way needs a public https `FRONTEND_URL`: Instagram fetches every image and video from this server (or from your
own bucket, when you use one).

## Unified login

You need a Meta **business portfolio** (https://business.facebook.com, free) to pick at sign-in. No Facebook Page is
needed.

1. Make the Meta app and fill in its basic settings by steps 1–4 of [facebook.md](facebook.md). The redirect URI for
   Instagram is `<FRONTEND_URL>/accounts/instagram/callback`.
2. Open **Facebook Login for Business → Configurations → Create configuration** and choose:
   - Login variation: **General**
   - Access token: **System-user access token**
   - Token expiration: **Never**. Meta recommends 60 days, but Postory cannot renew this token, so everyone would have
     to connect again every 60 days.
   - Assets: **Instagram accounts**
   - Permissions: `instagram_basic`, `instagram_content_publish`, `instagram_manage_comments`,
     `instagram_manage_insights` and `instagram_manage_contents` (this one deletes published posts)
3. The variation, token type and expiration cannot be changed later: a mistake there means a new configuration.
4. Copy the **Configuration ID** into `.env`, beside the Meta app's id and secret, and restart:

```
META_APP_ID=
META_APP_SECRET=
INSTAGRAM_CONFIG_ID=
```

In Channels choose **Instagram**. The sign-in opens on Facebook: pick the business portfolio, then the Instagram
account. Take the portfolio the account is already in; with another one, Meta shares the account with it.

## Instagram Login

Only for a Meta app that already has it. When both are set, Postory uses this one.

1. In your Meta app (https://developers.facebook.com/apps) open the use case **Manage messaging and content on
   Instagram** (the product "Instagram API with Instagram Login").
2. Under **API setup with Instagram login → Set up Instagram business login** add the redirect URL
   `<FRONTEND_URL>/accounts/instagram/callback`, the deauthorize callback `<FRONTEND_URL>/api/meta/deauthorize` and the
   data deletion URL `<FRONTEND_URL>/api/meta/data-deletion`.
3. Copy the **Instagram app ID** and **Instagram app secret** shown there (they differ from the Meta app's) into
   `.env`:

```
INSTAGRAM_APP_ID=
INSTAGRAM_APP_SECRET=
```

Permissions: `instagram_business_basic`, `instagram_business_content_publish`,
`instagram_business_manage_comments`, `instagram_business_manage_insights`. Published posts cannot be deleted from
Postory this way: Meta does not allow it.

## Through Facebook

Offered beside Instagram Login, once `META_APP_ID` and `META_APP_SECRET` are set too. Set up
[facebook.md](facebook.md) and add `<FRONTEND_URL>/accounts/instagram/callback` as a second valid OAuth redirect URI.
Permissions: `instagram_basic`, `instagram_content_publish`, `instagram_manage_comments`, `instagram_manage_insights`,
`instagram_manage_contents`, `pages_show_list`, `pages_read_engagement`, `business_management`.

## What to know

- Optional: `META_REDIRECT_URI_INSTAGRAM` overrides the callback of every way.
- **Until Meta reviews the app**, only people with a role on it (**App roles**) can connect. That is enough for your
  own accounts. For Instagram Login add each account under **App roles → Roles → Instagram Tester**; it accepts in
  Instagram (Settings → Apps and websites → Tester invites).
- A personal Instagram account cannot be connected: switch it to Business or Creator in the Instagram app first.
- Images go out as JPEG (Postory converts PNG and WebP). Captions: 2,200 characters, 30 hashtags.
