import { lang } from "next/root-params";

import { loadSiteLines } from "@/locales/site/server";

import { DEFAULT_LOCALE, isLocale, type Locale } from "./config";
import { makeSiteText, type SiteText } from "./siteText";

/** The language this page is rendered in (its `/[lang]` segment). Server components only. */
export async function siteLocale(): Promise<Locale> {
  const value = await lang();
  return isLocale(value) ? value : DEFAULT_LOCALE;
}

const texts = new Map<Locale, Promise<SiteText>>();

/** The site's text in a given language, read once per process: for a helper that already knows it. */
export function siteTextIn(locale: Locale): Promise<SiteText> {
  let text = texts.get(locale);
  if (!text) {
    text = locale === DEFAULT_LOCALE ? Promise.resolve(makeSiteText(locale, {})) : loadSiteLines(locale).then((lines) => makeSiteText(locale, lines));
    texts.set(locale, text);
  }
  return text;
}

/**
 * The public site's text for a SERVER component: `const { t, rich, tx } = await siteText()`.
 * A client component reads `useSiteText()` (components/i18n/useSiteText.ts).
 */
export async function siteText(): Promise<SiteText> {
  return siteTextIn(await siteLocale());
}
