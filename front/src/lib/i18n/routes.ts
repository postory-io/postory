import { ENGLISH_ROOTS, TRANSLATED_ROOTS } from "@/edition/publicRoots";

import { DEFAULT_LOCALE, PREFIXED_LOCALES, type Locale } from "./config";

const TRANSLATED = new Set<string>(TRANSLATED_ROOTS);
const ENGLISH = new Set<string>(ENGLISH_ROOTS);

/** A path under a translated root that is a file for machines, not a page. */
const isFile = (path: string) => /\.[a-z0-9]+$/i.test(path);

/** Splits `/es/features?x#y` into its language (null: none named) and the path without it. */
export function splitLocale(href: string): { locale: Locale | null; path: string } {
  for (const locale of PREFIXED_LOCALES) {
    if (href === `/${locale}`) return { locale, path: "/" };
    if (href.startsWith(`/${locale}/`)) return { locale, path: href.slice(locale.length + 1) };
    if (href.startsWith(`/${locale}?`) || href.startsWith(`/${locale}#`)) return { locale, path: `/${href.slice(locale.length + 1)}` };
  }
  return { locale: null, path: href };
}

const bare = (path: string) => path.split(/[?#]/, 1)[0];
const root = (path: string) => bare(path).split("/")[1] ?? "";

/** Does this path (no language prefix) have a page in every language? */
export function isTranslatedPath(path: string): boolean {
  if (!path.startsWith("/") || path.startsWith("//")) return false;
  const pathname = bare(path);
  return TRANSLATED.size > 0 && (pathname === "/" || (TRANSLATED.has(root(path)) && !isFile(pathname)));
}

/** A public page, in any language: its language is its own, never the reader's cookie. */
export function isPublicPath(path: string): boolean {
  return isTranslatedPath(path) || ENGLISH.has(root(path));
}

/** The URL of `href` in `locale`: prefixed when that page is translated, else as it is. */
export function localizeHref(href: string, locale: Locale): string {
  if (!href.startsWith("/") || href.startsWith("//")) return href;
  const { path } = splitLocale(href);
  if (locale === DEFAULT_LOCALE || !isTranslatedPath(path)) return path;
  return path === "/" ? `/${locale}` : path.startsWith("/?") || path.startsWith("/#") ? `/${locale}${path.slice(1)}` : `/${locale}${path}`;
}

/** The pathname a render sees, without its language segment: `/en/calendar`, `/es/pricing`. */
export function stripRenderLocale(pathname: string): string {
  if (pathname === `/${DEFAULT_LOCALE}`) return "/";
  if (pathname.startsWith(`/${DEFAULT_LOCALE}/`)) return pathname.slice(DEFAULT_LOCALE.length + 1);
  return splitLocale(pathname).path;
}
