# Mastodon

Nothing to register. When someone connects an account on a Mastodon server, Postory registers an app on that server
by itself (once per server) with the redirect `<FRONTEND_URL>/accounts/mastodon/callback`, and asks for the scopes it
needs to read the profile and post (`profile`, or `read:accounts` on servers older than 4.3, plus `write:statuses` and
`write:media`).

- If you change `FRONTEND_URL`, the next connect registers a new app on each server; already connected accounts keep
  working.
- A server can refuse app registrations or close sign-ups to apps; the person then sees that server's error.
- Character and media limits are read from each server, so a post respects its own server's rules.
