# Updating Postory

Releases are git tags named by version (`v1.4.0`), each described in [CHANGELOG.md](../CHANGELOG.md). Versions
follow semantic versioning: a patch release (`1.4.1`) only fixes; a minor release (`1.5.0`) adds and stays compatible;
a major release (`2.0.0`) may ask you to do something by hand, and its changelog entry says what.

## Every update

1. **Back up** ([SELF_HOSTING.md → Back up](../SELF_HOSTING.md#back-up)): the database dump, the files, and `.env`.
2. **Take the new release:**

   ```sh
   git fetch --tags
   git checkout v1.5.0
   ```

   If `.env` pins `POSTORY_VERSION`, set it to the same number without the `v` (`1.5.0`): the images follow
   `POSTORY_VERSION`, not the checkout. Run `main` only if you build the images yourself (`docker compose build`).

3. **Run `./setup.sh` again.** It keeps every value you have and adds any new secret the release needs.
4. **Take the new images and restart:**

   ```sh
   docker compose pull
   docker compose up -d
   docker compose restart proxy
   ```

   (Built from this checkout: `docker compose build` instead of `pull`. With `COMPOSE_PROFILES=subscriptions`, also
   `docker compose build ai-bridge`: that bridge is always built here.)

   The `migrate` service brings the database up to date before the app starts. Restarting `proxy` makes it read a
   changed `Caddyfile`.

5. **Check it:** `docker compose ps` shows every service running, and
   `docker compose exec back printenv APP_VERSION` the running version (`0.0.0-dev` when the images were built from a
   checkout).

## Skipping versions

You can update from any release straight to a newer one: migrations run in order. Read the changelog entries of every
release you skip for steps marked **Action needed**.

## If something goes wrong

- `docker compose logs migrate back` shows why the start stopped.
- To go back: `git checkout` the version you had (and set `POSTORY_VERSION` to its number without the `v`, e.g. `1.4.0`), put the backup back with
  `./restore.sh <folder>`, and `docker compose up -d`. A database migrated by a newer version does not run on an older
  one without that restore.
- Going back to 1.8.0 or older on Alpine or another BusyBox system, that release's `./restore.sh` refuses a good
  backup (`a file of … is not as the backup wrote it`, nothing is changed). Before restoring, take the script from the
  newer release: `git checkout v1.9.0 -- restore.sh`, and put it back afterwards with `git checkout HEAD -- restore.sh`.

## Linked to Postory Cloud

A linked server tells Postory Cloud its address and version. Keep linked servers on a recent release.
