"use client";

import { createContext, startTransition, use, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { IntlProvider as ReactIntlProvider, type IntlConfig } from "react-intl";

import { LocaleContext, ShowLanguageContext } from "@/components/i18n/useSiteText";
import { DirectionProvider } from "@radix-ui/react-direction";

import { DEFAULT_LOCALE, intlLocale, localeDir, type Locale } from "@/lib/i18n/config";
import { loadClientText, loadMessages, PUBLIC_ENGLISH, type Messages } from "@/lib/i18n/loadClientText";
import { browserLocale, readLocaleCookie } from "@/lib/i18n/localeCookie";
import { hasOwnLanguage, isPublicPath } from "@/lib/i18n/routes";
import { usePathname } from "@/lib/i18n/usePathname";

/** One for both providers, this one and `<AppText>`. */
export const onIntlError: IntlConfig["onError"] = (err) => {
  if (err.code === "MISSING_TRANSLATION") {
    console.warn("Missing translation:", err.message);
    return;
  }
  throw err;
};

/** For `<AppText>`: the page's own lines, and what tells the root the whole English has arrived. */
export const PageTextContext = createContext<{ own: Messages; addEnglish: (all: Messages) => void }>({
  own: {},
  addEnglish: () => undefined,
});

interface IntlProviderProps {
  /** The language the page is rendered in: its `/[lang]` segment. */
  locale?: Locale;
  children: ReactNode;
}

/**
 * The language of everything drawn: react-intl for the app's text, `useSiteText` for the
 * public site's. The server and the first client render agree (the page's language comes
 * from its URL or the cookie, next.config.ts), so no text flashes in another language.
 *
 * A page of one URL (the app, sign-in, the blog, the 404) can be drawn in another language
 * than its document: the reader picks one, the account has its own, or the server never got
 * the cookie. It switches in place, never by a reload: an unsaved form, a reset link's token
 * or a started draft lives only in the open page. On an English page (the blog, the API
 * docs, the legal texts) its own text stays, the header, footer and buttons around it switch,
 * and `<html lang>` and `dir` stay the page's.
 *
 * Its English is what a public page, sign-in and the root layout's own dialogs draw. The app's
 * pages stand in `<AppText>`, which has the rest, and gives it here too: a toast an app page
 * makes is drawn by the root's Toaster.
 */
export function IntlProvider({ locale: pageLocale = DEFAULT_LOCALE, children }: IntlProviderProps) {
  const pathname = usePathname();
  const oneUrl = Boolean(pathname) && !hasOwnLanguage(pathname, pageLocale);
  const isPublic = Boolean(pathname) && isPublicPath(pathname);
  const scope = isPublic ? "public" : "app";
  const [reader, setReader] = useState<Locale | null>(null);

  // The last language asked for wins, whichever file arrives first.
  const asked = useRef<Locale | null>(null);
  const show = useCallback(
    async (next: Locale) => {
      asked.current = next;
      await loadClientText(next, scope);
      if (asked.current === next) startTransition(() => setReader(next));
    },
    [scope],
  );

  useEffect(() => {
    if (!oneUrl) return;
    // A browser that keeps no cookie: what was picked on the page, else the browser's language.
    const wanted = readLocaleCookie() ?? asked.current ?? browserLocale();
    if (wanted && wanted !== (asked.current ?? pageLocale)) void show(wanted);
  }, [oneUrl, pageLocale, show]);

  const locale = (oneUrl && reader) || pageLocale;
  const own = locale === DEFAULT_LOCALE ? PUBLIC_ENGLISH : use(loadMessages(locale, scope));

  const [allEnglish, setAllEnglish] = useState<Messages | null>(null);
  const addEnglish = useCallback((all: Messages) => startTransition(() => setAllEnglish(all)), []);
  const messages = useMemo(() => (allEnglish ? { ...allEnglish, ...own } : own), [allEnglish, own]);
  const pageText = useMemo(() => ({ own, addEnglish }), [own, addEnglish]);

  useEffect(() => {
    const shown = isPublic ? pageLocale : locale;
    document.documentElement.lang = shown;
    document.documentElement.dir = localeDir(shown);
  }, [isPublic, pageLocale, locale]);

  return (
    <LocaleContext.Provider value={locale}>
    <ShowLanguageContext.Provider value={show}>
    <PageTextContext.Provider value={pageText}>
      <ReactIntlProvider
        locale={intlLocale(locale)}
        messages={messages}
        defaultLocale={DEFAULT_LOCALE}
        onError={onIntlError}
      >
        {/* Menus, selects and tabs open and move by it; the CSS by <html dir>. */}
        <DirectionProvider dir={localeDir(isPublic ? pageLocale : locale)}>{children}</DirectionProvider>
      </ReactIntlProvider>
    </PageTextContext.Provider>
    </ShowLanguageContext.Provider>
    </LocaleContext.Provider>
  );
}
