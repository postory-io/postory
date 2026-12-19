# Facebook Pages

Postory posts to Facebook Pages (Meta offers no API for personal profiles). It needs a public https `FRONTEND_URL`:
Meta accepts only https redirects and fetches each post's media from this server.

1. At https://developers.facebook.com/apps create a **Business** app (or one with the use case **Manage everything
   on your Page**) and add **Facebook Login for Business**.
2. Under **Facebook Login for Business → Settings** add the valid OAuth redirect URI
   `<FRONTEND_URL>/accounts/facebook/callback` (and, if you will also connect Instagram through Facebook,
   `<FRONTEND_URL>/accounts/instagram/callback`).
3. Under **App settings → Basic** fill in the privacy policy URL, terms URL, app icon and category, and under
   **Facebook Login for Business → Settings** (or App settings → Advanced) set:
   - Deauthorize callback URL: `<FRONTEND_URL>/api/meta/deauthorize`
   - Data deletion request URL: `<FRONTEND_URL>/api/meta/data-deletion`
4. Copy the app id and secret into `.env`:

```
META_APP_ID=
META_APP_SECRET=
```

Optional: `META_REDIRECT_URI_FACEBOOK` to override the callback; `META_LOGIN_CONFIG_ID` if you made a Facebook Login
for Business configuration (it then replaces the permission lists: include the Instagram ones of
[instagram.md](instagram.md) if you connect Instagram through Facebook).

Permissions asked for: `pages_show_list`, `pages_manage_posts`, `pages_manage_engagement`, `pages_read_engagement`,
`pages_read_user_content`, `read_insights`, `business_management`.

## What to know

- **Development mode:** until Meta reviews the app, only people with a role on it (administrator, developer or
  tester, under **App roles**) can connect, and only Pages they manage. That is enough for your own Pages.
- To open it to anyone, request **Advanced access** for the permissions above through App Review; Meta asks for
  business verification and a screen recording of each one in use.
- Page tokens do not expire while the person keeps their role on the Page; removing the app or the role ends them, and
  Meta tells this server through the deauthorize callback.
