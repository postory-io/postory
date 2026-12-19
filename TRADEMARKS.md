# Postory's name and logo

The code is free software under the AGPL ([LICENSE](LICENSE)). The name "Postory" and the Postory logo are not: they
are trademarks of Postory, and the licence gives no right to them. This page says what you may do with them.

## Without asking

- Run Postory, changed or not, for yourself, your team or your company, and call it "Postory" there.
- Pass on Postory's own releases unchanged (a mirror, a package, an image) under its name.
- Say truthfully that your product or service is "based on Postory", "a fork of Postory" or "works with Postory".
- Write about Postory, link to it, and show the logo in an article, a comparison or a tutorial about it.

## Forks that others use

If you give a changed version to others — publish or distribute it, or run it for clients, customers or the public:

- Give it **its own name**, one that will not be confused with Postory (not "Postory Pro", "PostoryX" or the like).
- **Replace the logo and icons:** `front/src/components/Logo.tsx`, `front/src/app/favicon.ico`,
  `front/src/app/icon0.svg`, `front/src/app/icon1.png`, `front/src/app/apple-icon.png`,
  `front/src/app/manifest.json`, and the letters' header (icon and wordmark) in
  `back/app/templates/email/base.html.j2`.
- Change the product name the interface and the letters show (`MAIL_FROM_NAME` in `.env` names the sender).
- Do not suggest that Postory made, supports or endorses it.

## A hosted service

If you run Postory as a service for others — clients, customers or the public — give the service your own name and
branding, even when it runs an unchanged release: the name "Postory" and its logo are not the brand of any service
but ours without our written consent. You may say truthfully what it runs, for example "Acme Hosting for Postory".
Say who runs it, and do not suggest that Postory made, supports or endorses it.

You keep the AGPL's obligations either way: keep the copyright and licence notices and offer your users the source.

## Postory Cloud

Linking your server to Postory Cloud uses Postory's service under its own terms; it gives no right to the name or logo
either.

## Asking

For anything else, or when you are unsure, write to us through an issue or the address in [SECURITY.md](SECURITY.md).
We say yes to most reasonable uses.
