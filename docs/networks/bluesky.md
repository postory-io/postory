# Bluesky

Nothing to register. A person signs in to their own Bluesky server through Bluesky's OAuth.

- With an https `FRONTEND_URL`, this server is a full OAuth client: Bluesky reads its description at
  `<FRONTEND_URL>/api/oauth/bluesky/client-metadata.json`, and the signing key is derived from `JWT_SECRET_KEY`,
  so nothing has to be made by hand. Changing `JWT_SECRET_KEY` changes that key; connected accounts then reconnect.
- On `http://localhost` it uses Bluesky's localhost client mode, which works for trying Postory on one computer.

Optional: `BLUESKY_CLIENT_SECRET_JWK` (a signing key of your own, so changing `JWT_SECRET_KEY` no longer makes
accounts reconnect), `BLUESKY_CLIENT_ID` (the address of the client metadata, if you serve it elsewhere) and
`BLUESKY_REDIRECT_URI`.
