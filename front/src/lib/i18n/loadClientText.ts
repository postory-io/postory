import { reportClientError } from "@/lib/reportClientError";

import { DEFAULT_LOCALE, localeDir, type Locale } from "./config";
import type { SiteDictionary } from "./siteText";
import enMessages from "@/locales/en.json";

export type Messages = Record<string, string>;
type Other = Exclude<Locale, "en">;

/**
 * The texts a browser needs in a language other than English, each its own chunk loaded
 * once and only by its readers: the app's catalogue, and the site lines its client
 * components draw. English is in the bundle. Held as promises so React's `use()` reads
 * them in render: the server's HTML and the first client render are in one language.
 *
 * A public page loads only the app lines it can draw (`locales/public/`, written by
 * `scripts/i18n.mjs public`): a fifth of the catalogue, on the pages search visitors open.
 *
 * The app's catalogues are named one by one, never by a `locales/${locale}.json` template: a template's
 * variable matches nested folders too, so that one compiled every JSON under `locales/` for the browser
 * (the server-only `site/`, the glossary), and the prod build's memory went with it.
 * The type makes a new language add its line. `public/` holds nothing but what a browser loads.
 */
export type TextScope = "app" | "public";
const APP: Record<Other, () => Promise<{ default: Messages }>> = {
  ar: () => import("../../locales/ar.json"),
  cs: () => import("../../locales/cs.json"),
  de: () => import("../../locales/de.json"),
  es: () => import("../../locales/es.json"),
  fr: () => import("../../locales/fr.json"),
  he: () => import("../../locales/he.json"),
  id: () => import("../../locales/id.json"),
  it: () => import("../../locales/it.json"),
  ja: () => import("../../locales/ja.json"),
  ko: () => import("../../locales/ko.json"),
  nl: () => import("../../locales/nl.json"),
  pl: () => import("../../locales/pl.json"),
  pt: () => import("../../locales/pt.json"),
  ru: () => import("../../locales/ru.json"),
  th: () => import("../../locales/th.json"),
  tr: () => import("../../locales/tr.json"),
  uk: () => import("../../locales/uk.json"),
  vi: () => import("../../locales/vi.json"),
  zh: () => import("../../locales/zh.json"),
};
const MESSAGES: Record<TextScope, (locale: Other) => Promise<{ default: Messages }>> = {
  app: (locale) => APP[locale](),
  public: (locale) => import(`../../locales/public/${locale}.json`),
};
/** The client areas of `locales/site/<lang>/`, in one file (`scripts/i18n.mjs public` writes it). */
const site = (locale: Other): Promise<{ default: SiteDictionary }> => import(`../../locales/public/site/${locale}.json`);

const messages = new Map<string, Promise<Messages>>();
const dictionaries = new Map<string, Promise<SiteDictionary>>();

/**
 * One load per document, and it never rejects: a file that did not arrive leaves the page
 * in English (reported), never in its error screen.
 */
function once<T>(cache: Map<string, Promise<T>>, key: string, load: () => Promise<T>, english: T): Promise<T> {
  const known = cache.get(key);
  if (known) return known;
  const started = load().catch((error: unknown) => {
    reportClientError(`load the ${key} texts`, error);
    return english;
  });
  cache.set(key, started);
  return started;
}

export const ENGLISH_MESSAGES: Messages = enMessages;

const HANDLE = /@\{\w+\}|\{(?:handle|handles|account|accounts)\}/g;

/**
 * An @handle inside a right-to-left sentence set apart by its own direction (invisible marks): else its "@" lands
 * on the other side of the name. The catalogues themselves hold no marks (TRANSLATING.md).
 */
export const setHandlesApart = (texts: Messages): Messages =>
  Object.fromEntries(Object.entries(texts).map(([key, text]) => [key, text.replace(HANDLE, "\u2068$&\u2069")]));

/** en under the language: a key its catalogue lacks shows its English. */
export function loadMessages(locale: Other, scope: TextScope = "app"): Promise<Messages> {
  return once(messages, `${scope} ${locale}`, () => MESSAGES[scope](locale).then((m) => ({
    ...enMessages, ...(localeDir(locale) === "rtl" ? setHandlesApart(m.default) : m.default),
  })), ENGLISH_MESSAGES);
}

export function loadSiteDictionary(locale: Other): Promise<SiteDictionary> {
  return once(dictionaries, locale, () => site(locale).then((m) => m.default), {});
}

/** Everything for a language, before switching a drawn page to it. */
export async function loadClientText(locale: Locale, scope: TextScope): Promise<void> {
  if (locale === DEFAULT_LOCALE) return;
  await Promise.all([loadMessages(locale, scope), loadSiteDictionary(locale)]);
}
