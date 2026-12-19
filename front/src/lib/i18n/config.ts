/**
 * The languages the site and the app are shown in: the one list. Plain data and
 * pure functions, read by next.config.ts, middleware-free server code and the
 * browser alike.
 *
 * Where the language of a page comes from:
 *   - a PUBLIC page with translations (routes.ts) says it in its URL: no prefix is
 *     English, `/es/…`, `/uk/…` and so on are the others. One URL is always one language,
 *     which is what search engines index and Cloudflare caches;
 *   - every other page (the app, sign-in, settings) has one URL, and its language is
 *     the `LOCALE_COOKIE` (next.config.ts rewrites it to that language's render).
 *
 * To add a language: locales/TRANSLATING.md, "A new language".
 */
export const LOCALES = [
  "en", "es", "de", "fr", "it", "pt", "nl", "pl", "cs", "uk", "ru", "tr", "he", "ar", "id", "vi", "th", "zh", "ja", "ko",
] as const;
export type Locale = (typeof LOCALES)[number];

export const DEFAULT_LOCALE = "en" satisfies Locale;
/** The languages a URL names with a prefix. */
export const PREFIXED_LOCALES = LOCALES.filter((l): l is Exclude<Locale, "en"> => l !== DEFAULT_LOCALE);

/** Each language by its own name, as its speaker looks for it. Portuguese is Brazil's, Chinese is simplified. */
export const LOCALE_NAMES: Record<Locale, string> = {
  en: "English", es: "Español", de: "Deutsch", fr: "Français", it: "Italiano", pt: "Português", nl: "Nederlands",
  pl: "Polski", cs: "Čeština", uk: "Українська", ru: "Русский", tr: "Türkçe", he: "עברית", ar: "العربية",
  id: "Indonesia", vi: "Tiếng Việt", th: "ไทย", zh: "中文", ja: "日本語", ko: "한국어",
};
/** `og:locale`. */
export const OG_LOCALES: Record<Locale, string> = {
  en: "en_US", es: "es_ES", de: "de_DE", fr: "fr_FR", it: "it_IT", pt: "pt_BR", nl: "nl_NL", pl: "pl_PL", cs: "cs_CZ",
  uk: "uk_UA", ru: "ru_RU", tr: "tr_TR", he: "he_IL", ar: "ar_AR", id: "id_ID", vi: "vi_VN", th: "th_TH", zh: "zh_CN",
  ja: "ja_JP", ko: "ko_KR",
};

/** The languages read from right to left; their pages carry `dir="rtl"` (scripts/css-logical.mjs turns the layout). */
export const RTL_LOCALES: readonly Locale[] = ["he", "ar"];
export const localeDir = (locale: Locale): "rtl" | "ltr" => (RTL_LOCALES.includes(locale) ? "rtl" : "ltr");

/** What Intl formats by: Thai's own default counts years from the Buddha (2569), and the date pickers do not. */
export const intlLocale = (locale: Locale): string => (locale === "th" ? "th-u-ca-gregory" : locale);

/**
 * The reader's language: set by the switcher, by the account's saved language at
 * sign-in, or on a first visit from the browser's languages (localeBootScript).
 * A cookie, not only localStorage: next.config.ts picks the app's render by it.
 */
export const LOCALE_COOKIE = "postory_locale";

/** Browser languages that are not the one of ours they start like: our Chinese is simplified, theirs the traditional script. */
export const OTHER_SCRIPT = "^zh-(tw|hk|mo|hant)";

export function isLocale(value: unknown): value is Locale {
  return typeof value === "string" && (LOCALES as readonly string[]).includes(value);
}
