# X

1. Sign in at https://console.x.com (the X Developer Console) and create a new app.
2. Under the app's **User authentication settings**:
   - App permissions: **Read and write** (add **Request email from users** if people will sign in with X).
   - Type of app: **Web App, Automated App or Bot** (a confidential client: it has a client secret).
   - Callback URI: `<FRONTEND_URL>/accounts/x/callback`; for signing in with X add `<FRONTEND_URL>/auth/x/callback`.
   - Website URL, terms of service and privacy policy: your own (see [the templates](../legal/privacy-template.md)).
3. Copy the **OAuth 2.0 Client ID and Client Secret** (not the API key and secret of OAuth 1.0a) into `.env`:

```
X_CLIENT_ID=
X_CLIENT_SECRET=
```

Optional: `X_REDIRECT_URI`, `X_AUTH_REDIRECT_URI` to override the two callback addresses.

Postory asks for the scopes `tweet.read tweet.write users.read media.write offline.access` (plus `users.email`
when someone signs in with X).

## What to know

- **Posting costs money.** X bills the developer account that owns the app for each API call under its pay-per-use
  pricing; a post that carries a link costs more than one without. At the time of writing that was about $0.015 per
  post and $0.20 per post with a link. Check the current prices and add credit in the developer portal before you
  schedule anything: a post fails when the account has no credit.
- **Analytics reads through the same X app.** Your posts, replies, their numbers and the replies you receive come in
  through the official X API v2 with your own connected token, and each post it reads is billed to the developer
  account (at the time of writing about $0.005 a post, $0.001 for your own posts when you own the X app). Postory reads in pages of 100 and only as far back as a walk needs. X keeps search for the last 7 days, so
  replies under an older post are not walked; when X limits reads (HTTP 429), the import waits and tries later.
- Tokens refresh by themselves (`offline.access`); a person reconnects only after revoking the app in X.
