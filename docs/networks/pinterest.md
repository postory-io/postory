# Pinterest

1. At https://developers.pinterest.com/apps connect a Pinterest **business** account and create an app. Pinterest
   asks for your privacy policy URL and what the app does.
2. Add the redirect URI `<FRONTEND_URL>/accounts/pinterest/callback`, then copy the app id and secret key into `.env`:

```
PINTEREST_CLIENT_ID=
PINTEREST_CLIENT_SECRET=
```

Optional: `PINTEREST_REDIRECT_URI`; `PINTEREST_API_BASE` (below).

Scopes: `boards:read`, `boards:write`, `pins:read`, `pins:write`, `user_accounts:read`.

## What to know

- **Trial access first.** A new app has Trial access: what it creates is visible only to the account that made it, and
  Pinterest expects test calls to go to its sandbox host. Set
  `PINTEREST_API_BASE=https://api-sandbox.pinterest.com/v5` while on Trial access if Pinterest refuses production
  calls, and remove it after Pinterest grants **Standard access** (apply in the app's page; they ask for a short video
  of the integration).
- Pinterest fetches the images of an image Pin from this server, so image Pins need a `FRONTEND_URL` it can reach.
  Videos are uploaded directly.
- Tokens last 30 days and Postory refreshes them before they end; a person reconnects only after revoking the app
  (or when the server was off for 60 days).
