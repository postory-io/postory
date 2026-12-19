"use client";

import { createContext, use, useContext, useMemo } from "react";

import { DEFAULT_LOCALE, type Locale } from "@/lib/i18n/config";
import { loadSiteDictionary } from "@/lib/i18n/loadClientText";
import { makeSiteText, type SiteText } from "@/lib/i18n/siteText";

/** The language the interface is drawn in (IntlProvider sets it). */
export const LocaleContext = createContext<Locale>(DEFAULT_LOCALE);

export function useLocale(): Locale {
  return useContext(LocaleContext);
}

/**
 * Redraws the open page in another language and keeps everything on it: what is typed, a
 * one-time link's token, an upload. For a page of one URL (the app, sign-in); a translated
 * public page has its own URL per language. IntlProvider gives it.
 */
export const ShowLanguageContext = createContext<(locale: Locale) => Promise<void>>(async () => {});

const ENGLISH = makeSiteText(DEFAULT_LOCALE, {});

/**
 * The public site's text for a CLIENT component: `const { t, rich } = useSiteText()`.
 * Its lines live in a client area (`locales/site/<lang>/{chrome,ui,tools-ui}.json`); text
 * a server component hands down as a prop is translated there already.
 */
export function useSiteText(): SiteText {
  const locale = useLocale();
  const dictionary = locale === DEFAULT_LOCALE ? null : use(loadSiteDictionary(locale));
  return useMemo(() => (dictionary ? makeSiteText(locale, dictionary) : ENGLISH), [locale, dictionary]);
}
