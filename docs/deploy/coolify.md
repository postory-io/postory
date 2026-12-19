# Postory on Coolify

Coolify runs `docker-compose.yml` from this repository as it is. Its proxy takes the domain and the https certificate;
Postory's own `proxy` service stays, without https, because it still splits the one address between the pages, the
API and MCP server, and the file store (with the headers that keep uploaded files from running anything), and lets
uploads reach 110 MB. Removing it would mean rebuilding those routes in Coolify's proxy, which we do not support.

## 1. Make the settings

On any computer with Docker and `openssl`:

```sh
git clone https://github.com/postory-io/postory.git && cd postory
cp .env.example .env
```

In `.env`, set `BEHIND_PROXY=true` (to link Postory Cloud, also `POSTORY_CLOUD_KEY=<your key>`) and add two lines:

```sh
PROXY_LISTEN=127.0.0.1:0          # no port of the server is taken: Coolify reaches the proxy over its own network
TRUSTED_PROXIES=private_ranges    # believe the visitor's address that Coolify's proxy passes on
```

Then `./setup.sh https://postory.example.com` (your domain). It writes every secret into `.env`. Keep that file
somewhere safe: without its `TOKEN_ENCRYPTION_KEY` every connected account has to be connected again.

## 2. Create the resource

1. **New resource → Public repository** (or your fork), `https://github.com/postory-io/postory`, branch `main` or a
   release tag; **Build pack: Docker Compose**, file `/docker-compose.yml`.
2. **Environment variables → Developer view:** paste the whole `.env`.
3. **General → Build pipeline:** turn on **Preserve repository during deployment**. The proxy's `Caddyfile` and the
   database role script (`back/scripts/create_app_role.sql`) are mounted from the repository.
4. **Domains:** give the `proxy` service `https://postory.example.com` (it listens on 80, Coolify's default). Leave
   every other service without a domain.
5. Point the domain's DNS at the server and **Deploy**. The first start runs the migrations, then the app; it takes a
   few minutes (longer where it builds the images instead of pulling a published release).

Open `https://postory.example.com/register` and make the owner's account with `OWNER_CODE` from `.env`.

## Good to know

- Coolify gives its variables to every service, the chat worker (`agent-worker`) too, which `docker-compose.yml`
  otherwise keeps to the few keys it names. Weigh that if people you do not trust write in the chat.
- **Update:** follow [docs/updating.md](../updating.md) on your saved `.env` (`./setup.sh` again adds any new secret),
  paste any new lines into Coolify, set the release (`POSTORY_VERSION`, or the branch or tag) and redeploy.
- **Back up** the `postgres`, `files` and (with your own AI subscriptions) `ai-auth` volumes (Coolify's volume backups, or `docker run` a dump yourself) and keep
  `.env` beside them. The `caddy` volume is unused here.
- Your own Claude, ChatGPT, Grok or Gemini subscription: add `COMPOSE_PROFILES=subscriptions`, then
  [local_ai/README.md](../../local_ai/README.md).
