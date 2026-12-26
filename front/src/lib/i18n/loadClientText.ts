import { reportClientError } from "@/lib/reportClientError";

import { DEFAULT_LOCALE, localeDir, type Locale } from "./config";
import { readLocaleFile } from "./localeFile";
import type { SiteDictionary } from "./siteText";
import publicEnglish from "@/locales/public/en.json";

export type Messages = Record<string, string>;
type Other = Exclude<Locale, "en">;

/**
 * The texts a browser needs in a language other than English, each its own file (localeFile.ts)
 * loaded once and only by its readers: the app's catalogue, and the site lines its client
 * components draw. English is in the bundle: what a public page can draw on every page, the
 * whole catalogue only under `<AppText>`. Held as promises so React's `use()` reads
 * them in render: the server's HTML and the first client render are in one language.
 *
 * A public page loads only the app lines it can draw (`locales/public/`, written by
 * `scripts/i18n.mjs public`): a fifth of the catalogue, on the pages search visitors open.
 *
 * Every file is named in full, never by a template: Turbopack takes the first file a template's URL
 * matches, so `public/${locale}.json` would give every language the Arabic one. The type makes
 * a new language add its lines. `public/` holds nothing but what a browser loads.
 */
export type TextScope = "app" | "public";
/** `site`: the client areas of `locales/site/<lang>/` in one file (`scripts/i18n.mjs public` writes it). */
const FILES: Record<Other, Record<TextScope | "site", () => URL>> = {
  ar: {
    app: () => new URL("../../locales/ar.json", import.meta.url),
    public: () => new URL("../../locales/public/ar.json", import.meta.url),
    site: () => new URL("../../locales/public/site/ar.json", import.meta.url),
  },
  cs: {
    app: () => new URL("../../locales/cs.json", import.meta.url),
    public: () => new URL("../../locales/public/cs.json", import.meta.url),
    site: () => new URL("../../locales/public/site/cs.json", import.meta.url),
  },
  de: {
    app: () => new URL("../../locales/de.json", import.meta.url),
    public: () => new URL("../../locales/public/de.json", import.meta.url),
    site: () => new URL("../../locales/public/site/de.json", import.meta.url),
  },
  es: {
    app: () => new URL("../../locales/es.json", import.meta.url),
    public: () => new URL("../../locales/public/es.json", import.meta.url),
    site: () => new URL("../../locales/public/site/es.json", import.meta.url),
  },
  fr: {
    app: () => new URL("../../locales/fr.json", import.meta.url),
    public: () => new URL("../../locales/public/fr.json", import.meta.url),
    site: () => new URL("../../locales/public/site/fr.json", import.meta.url),
  },
  he: {
    app: () => new URL("../../locales/he.json", import.meta.url),
    public: () => new URL("../../locales/public/he.json", import.meta.url),
    site: () => new URL("../../locales/public/site/he.json", import.meta.url),
  },
  id: {
    app: () => new URL("../../locales/id.json", import.meta.url),
    public: () => new URL("../../locales/public/id.json", import.meta.url),
    site: () => new URL("../../locales/public/site/id.json", import.meta.url),
  },
  it: {
    app: () => new URL("../../locales/it.json", import.meta.url),
    public: () => new URL("../../locales/public/it.json", import.meta.url),
    site: () => new URL("../../locales/public/site/it.json", import.meta.url),
  },
  ja: {
    app: () => new URL("../../locales/ja.json", import.meta.url),
    public: () => new URL("../../locales/public/ja.json", import.meta.url),
    site: () => new URL("../../locales/public/site/ja.json", import.meta.url),
  },
  ko: {
    app: () => new URL("../../locales/ko.json", import.meta.url),
    public: () => new URL("../../locales/public/ko.json", import.meta.url),
    site: () => new URL("../../locales/public/site/ko.json", import.meta.url),
  },
  nl: {
    app: () => new URL("../../locales/nl.json", import.meta.url),
    public: () => new URL("../../locales/public/nl.json", import.meta.url),
    site: () => new URL("../../locales/public/site/nl.json", import.meta.url),
  },
  pl: {
    app: () => new URL("../../locales/pl.json", import.meta.url),
    public: () => new URL("../../locales/public/pl.json", import.meta.url),
    site: () => new URL("../../locales/public/site/pl.json", import.meta.url),
  },
  pt: {
    app: () => new URL("../../locales/pt.json", import.meta.url),
    public: () => new URL("../../locales/public/pt.json", import.meta.url),
    site: () => new URL("../../locales/public/site/pt.json", import.meta.url),
  },
  ru: {
    app: () => new URL("../../locales/ru.json", import.meta.url),
    public: () => new URL("../../locales/public/ru.json", import.meta.url),
    site: () => new URL("../../locales/public/site/ru.json", import.meta.url),
  },
  th: {
    app: () => new URL("../../locales/th.json", import.meta.url),
    public: () => new URL("../../locales/public/th.json", import.meta.url),
    site: () => new URL("../../locales/public/site/th.json", import.meta.url),
  },
  tr: {
    app: () => new URL("../../locales/tr.json", import.meta.url),
    public: () => new URL("../../locales/public/tr.json", import.meta.url),
    site: () => new URL("../../locales/public/site/tr.json", import.meta.url),
  },
  uk: {
    app: () => new URL("../../locales/uk.json", import.meta.url),
    public: () => new URL("../../locales/public/uk.json", import.meta.url),
    site: () => new URL("../../locales/public/site/uk.json", import.meta.url),
  },
  vi: {
    app: () => new URL("../../locales/vi.json", import.meta.url),
    public: () => new URL("../../locales/public/vi.json", import.meta.url),
    site: () => new URL("../../locales/public/site/vi.json", import.meta.url),
  },
  zh: {
    app: () => new URL("../../locales/zh.json", import.meta.url),
    public: () => new URL("../../locales/public/zh.json", import.meta.url),
    site: () => new URL("../../locales/public/site/zh.json", import.meta.url),
  },
};
const PATHS: Record<TextScope | "site", string> = { app: "", public: "public/", site: "public/site/" };

function read<T>(kind: TextScope | "site", locale: Other): Promise<T> {
  return readLocaleFile<T>(`${PATHS[kind]}${locale}.json`, FILES[locale][kind]);
}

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

/** The English every page carries: the lines of the public pages, sign-in and the root layout's own dialogs. */
export const PUBLIC_ENGLISH: Messages = publicEnglish;

const HANDLE = /@\{\w+\}|\{(?:handle|handles|account|accounts)\}/g;

/**
 * An @handle inside a right-to-left sentence set apart by its own direction (invisible marks): else its "@" lands
 * on the other side of the name. The catalogues themselves hold no marks (TRANSLATING.md).
 */
export const setHandlesApart = (texts: Messages): Messages =>
  Object.fromEntries(Object.entries(texts).map(([key, text]) => [key, text.replace(HANDLE, "\u2068$&\u2069")]));

/** English under the language, as far as every page carries it; `<AppText>` and `serverIntl` lay the rest. */
export function loadMessages(locale: Other, scope: TextScope = "app"): Promise<Messages> {
  return once(messages, `${scope} ${locale}`, () => read<Messages>(scope, locale).then((m) => ({
    ...PUBLIC_ENGLISH, ...(localeDir(locale) === "rtl" ? setHandlesApart(m) : m),
  })), PUBLIC_ENGLISH);
}

export function loadSiteDictionary(locale: Other): Promise<SiteDictionary> {
  return once(dictionaries, locale, () => read<SiteDictionary>("site", locale), {});
}

/** Everything for a language, before switching a drawn page to it. */
export async function loadClientText(locale: Locale, scope: TextScope): Promise<void> {
  if (locale === DEFAULT_LOCALE) return;
  await Promise.all([loadMessages(locale, scope), loadSiteDictionary(locale)]);
}
