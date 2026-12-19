# Instagram

Postory publishes to Instagram **professional** accounts (Business or Creator). A person connects one of two ways:

- **Instagram Login** — no Facebook Page needed. Uses `INSTAGRAM_APP_ID`.
- **Through Facebook** — the Instagram account linked to a Page they manage. Uses the Meta app of
  [facebook.md](facebook.md) (`META_APP_ID`); deleting published posts works only this way.

Instagram appears in Channels only once `INSTAGRAM_APP_ID` and `INSTAGRAM_APP_SECRET` are set; the Facebook way
needs `META_APP_ID` and `META_APP_SECRET` as well.

Both need a public https `FRONTEND_URL`: Instagram fetches every image and video from this server (or from your own
bucket, when you use one).

## Instagram Login

1. In your Meta app (https://developers.facebook.com/apps) add the use case **Manage messaging and content on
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
`instagram_business_manage_comments`, `instagram_business_manage_insights`.

## Through Facebook

Set up [facebook.md](facebook.md) and add `<FRONTEND_URL>/accounts/instagram/callback` as a second valid OAuth
redirect URI. Permissions: `instagram_basic`, `instagram_content_publish`, `instagram_manage_comments`,
`instagram_manage_insights`, `instagram_manage_contents`, `pages_show_list`, `pages_read_engagement`,
`business_management`.

Optional: `META_REDIRECT_URI_INSTAGRAM` overrides the callback of both ways.

## What to know

- **Development mode:** until Meta reviews the app, only accounts with a role on it can connect. For Instagram Login
  add each account under **App roles → Roles → Instagram Tester**; it accepts in Instagram (Settings → Apps and
  websites → Tester invites).
- A personal Instagram account cannot be connected: switch it to Business or Creator in the Instagram app first.
- Images go out as JPEG (Postory converts PNG and WebP). Captions: 2,200 characters, 30 hashtags.
