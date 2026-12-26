import type { NextConfig } from "next";

import { ARTICLE_ROOTS, ENGLISH_ROOTS, TRANSLATED_ROOTS } from "@/edition/publicRoots";

import { DEFAULT_LOCALE, LOCALE_COOKIE, PREFIXED_LOCALES } from "./src/lib/i18n/config";

type Rewrites = Extract<Awaited<ReturnType<NonNullable<NextConfig["rewrites"]>>>, unknown[]>;
type Redirects = Awaited<ReturnType<NonNullable<NextConfig["redirects"]>>>;

/**
 * Every page file is under `app/[lang]/`; these rules say which language a URL shows.
 *
 *   /es/pricing   a public page names its language: served as it is, no rule needed
 *   /pricing      the same page in English, at the address it always had → /en/pricing
 *   /blog/…       English public pages → /en/blog/…
 *   /ja/blog/x    an article in a language it has: served as it is; one it lacks, the page sends to /blog/x
 *   /calendar     the app: one address, the language of the reader's cookie → /es/calendar
 *
 * A public page never reads the cookie, so one URL is one document: Cloudflare caches it
 * for everybody and a search engine sees what a person does.
 *
 * Rewrites run after real files and routes (`/llms.txt`, `/api/csp-report`, images), so only
 * page URLs get here. Paths of other services are left out for the dev proxy.
 */
const PREFIX = PREFIXED_LOCALES.join("|");
const NOT_A_PAGE = `(?:_next|api|ingest|mcp|\\.well-known|${DEFAULT_LOCALE}|${PREFIX})(?:/|$)`;
/** `/blog/<slug>`, one segment: the tag and preview pages under it are English only. */
const ARTICLE = ARTICLE_ROOTS.length ? `|(?:${ARTICLE_ROOTS.join("|")})/[^/]+$` : "";
const PUBLIC = `(?:${[...TRANSLATED_ROOTS, ...ENGLISH_ROOTS].join("|")})(?:/|$)`;

export function localeRewrites(): Rewrites {
  const app = `/:path((?!${NOT_A_PAGE}|${PUBLIC}).+)`;
  return [
    { source: "/", destination: `/${DEFAULT_LOCALE}` },
    { source: `/:path((?=${PUBLIC}).+)`, destination: `/${DEFAULT_LOCALE}/:path` },
    ...PREFIXED_LOCALES.map((locale) => ({
      source: app,
      has: [{ type: "cookie" as const, key: LOCALE_COOKIE, value: locale }],
      destination: `/${locale}/:path`,
    })),
    { source: app, destination: `/${DEFAULT_LOCALE}/:path` },
  ];
}

/** One page, one address: `/en/…` is the plain URL, and a prefix on a page with no translation drops. */
export function localeRedirects(): Redirects {
  return [
    { source: `/${DEFAULT_LOCALE}`, destination: "/", permanent: true },
    // With no page in every language, a bare prefix names nothing either.
    ...(TRANSLATED_ROOTS.length ? [] : [{ source: `/(${PREFIX})`, destination: "/", permanent: false }]),
    { source: `/${DEFAULT_LOCALE}/:path+`, destination: "/:path+", permanent: true },
    { source: `/(${PREFIX})/:path((?!(?:${TRANSLATED_ROOTS.join("|")})(?:/|$)${ARTICLE}).+)`, destination: "/:path", permanent: false },
  ];
}
