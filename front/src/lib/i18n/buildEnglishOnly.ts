import { DEFAULT_LOCALE, type Locale } from "./config";

/**
 * What `next build` renders of a page that has one URL for every reader. The root layout asks for all
 * twenty languages; a layout that re-exports this keeps English alone, for every page under it:
 *   - the app, sign-in and settings: another language is rendered on its first request and kept after that, like any
 *     static page;
 *   - the blog, the API docs and the legal texts: they have no address in another language at all.
 * The translated public pages (routes.ts) never use it: search engines get them ready-made. buildEnglishOnly.test.ts
 * holds both sides.
 */
export function generateStaticParams(): { lang: Locale }[] {
  return [{ lang: DEFAULT_LOCALE }];
}
