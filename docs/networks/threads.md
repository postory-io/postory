# Threads

Threads apps are Meta apps. Postory needs a public https `FRONTEND_URL`: Meta accepts only https redirects, and
Threads fetches the images and videos of each post from this server.

1. At https://developers.facebook.com/apps create an app with the use case **Access the Threads API**.
2. In the use case's settings add the permissions `threads_basic`, `threads_content_publish`,
   `threads_manage_replies`, `threads_read_replies`, `threads_manage_insights` and `threads_delete`.
3. Under its settings set:
   - Redirect callback URL: `<FRONTEND_URL>/accounts/threads/callback`
   - Uninstall callback URL: `<FRONTEND_URL>/api/meta/deauthorize`
   - Delete callback URL: `<FRONTEND_URL>/api/meta/data-deletion`
4. Copy the **Threads app ID** and **Threads app secret** (from the use case, not the main Meta app id) into `.env`:

```
THREADS_APP_ID=
THREADS_APP_SECRET=
```

Optional: `THREADS_REDIRECT_URI`.

## What to know

- **Development mode:** until Meta reviews the app, only people with a role on it can connect. Add each one under
  **App roles → Roles → Threads Tester**; they accept the invitation in Threads (Settings → Account → Website
  permissions → Invites). That is enough for your own accounts.
- To open it to anyone, submit the permissions above for App Review; Meta asks for business verification, a privacy
  policy URL and a screen recording of each permission in use.
- Tokens last 60 days and Postory refreshes them before they end.
- Postory asks for `threads_delete` (deleting published posts) only from this server's owner and its admins; other
  accounts connect without it. Leave it out of step 2 and the owner's connect fails.
