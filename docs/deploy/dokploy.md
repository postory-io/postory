# Postory on Dokploy

Dokploy runs `docker-compose.yml` from this repository as it is. Its Traefik takes the domain and the https
certificate; Postory's own `proxy` service stays, without https, because it still splits the one address between the
pages, the API and MCP server, and the file store (with the headers that keep uploaded files from running anything),
and lets uploads reach 110 MB. Removing it would mean rebuilding those routes in Traefik, which we do not support.

## 1. Make the settings

On any computer with Docker and `openssl`:

```sh
git clone https://github.com/postory-io/postory.git && cd postory
cp .env.example .env
```

In `.env`, set `BEHIND_PROXY=true` (to link Postory Cloud, also `POSTORY_CLOUD_KEY=<your key>`) and add two lines:

```sh
PROXY_LISTEN=127.0.0.1:0          # no port of the server is taken: Traefik reaches the proxy over Docker's network
TRUSTED_PROXIES=private_ranges    # believe the visitor's address that Traefik passes on
```

Then `./setup.sh https://postory.example.com` (your domain). It writes every secret into `.env`. Keep that file
somewhere safe: without its `TOKEN_ENCRYPTION_KEY` every connected account has to be connected again.

## 2. Create the service

1. In a project, **Create Service → Compose**, type **Docker Compose**. **Provider: Git** (or GitHub),
   `https://github.com/postory-io/postory.git`, branch `main` or a release tag; compose path `./docker-compose.yml`.
2. **Environment:** paste the whole `.env`. Dokploy writes it as `.env` beside `docker-compose.yml`, where the compose
   file reads it.
3. **Advanced → Isolated Deployments:** turn it on. Postory's services are called `postgres`, `redis`, `back`, `front`
   and `files`; on Dokploy's shared network those names could reach another app's services.
4. **Domains → Add Domain:** service `proxy`, host `postory.example.com`, path `/`, container port `80`, HTTPS on with
   Let's Encrypt. Leave every other service without a domain.
5. Point the domain's DNS at the server and **Deploy**. The first start runs the migrations, then the app; it takes a
   few minutes (longer where it builds the images instead of pulling a published release).

Open `https://postory.example.com/register` and make the owner's account with `OWNER_CODE` from `.env`.

## Good to know

- The proxy's `Caddyfile` and the database role script (`back/scripts/create_app_role.sql`) are mounted from the
  repository. If a redeploy ever leaves `proxy` or `db-role` without its file, add it under **Advanced → Mounts** as a
  file mount with the same content and point that line of `docker-compose.yml` (in your fork) at it.
- **Update:** follow [docs/updating.md](../updating.md) on your saved `.env` (`./setup.sh` again adds any new secret),
  paste any new lines into Dokploy, set the release (`POSTORY_VERSION`, or the branch or tag) and redeploy.
- **Back up** the `postgres`, `files` and (with your own AI subscriptions) `ai-auth` volumes (Dokploy's volume backups, or a dump of your own) and keep `.env`
  beside them. The `caddy` volume is unused here.
- Your own Claude, ChatGPT, Grok or Gemini subscription: add `COMPOSE_PROFILES=subscriptions`, then
  [local_ai/README.md](../../local_ai/README.md).
