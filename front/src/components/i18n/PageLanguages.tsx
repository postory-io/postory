"use client";

import { createContext, useContext, type ReactNode } from "react";

import { DEFAULT_LOCALE, type Locale } from "@/lib/i18n/config";
import { isArticlePath, isTranslatedPath, localizeHref } from "@/lib/i18n/routes";

interface Article {
  /** The language the article itself is in; the interface around an English one can be in another. */
  locale: Locale;
  /** The languages it has besides English. */
  languages: readonly Locale[];
}

const ArticleContext = createContext<Article>({ locale: DEFAULT_LOCALE, languages: [] });

/** An article says which languages it has: the switcher links to them. */
export function PageLanguages({ locale, languages, children }: Article & { children: ReactNode }) {
  return <ArticleContext.Provider value={{ locale, languages }}>{children}</ArticleContext.Provider>;
}

/**
 * The address of the open page (`pathname`, no language prefix) in a language; null when that
 * language redraws the page where it is.
 */
export function usePageHref(pathname: string): (locale: Locale) => string | null {
  const article = useContext(ArticleContext);
  return (locale) => {
    if (isTranslatedPath(pathname)) return localizeHref(pathname, locale);
    if (!isArticlePath(pathname)) return null;
    if (article.languages.includes(locale)) return `/${locale}${pathname}`;
    // From a translation, a language it lacks opens the English article; the English one is redrawn in place.
    return locale === DEFAULT_LOCALE || article.locale !== DEFAULT_LOCALE ? pathname : null;
  };
}
