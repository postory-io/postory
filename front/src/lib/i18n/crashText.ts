import { useEffect, useState } from "react";

import { DEFAULT_LOCALE, type Locale } from "./config";
import { loadMessages, type Messages } from "./loadClientText";
import { readLocaleCookie } from "./localeCookie";
import { isPublicPath, splitLocale } from "./routes";

interface CrashText {
  locale: Locale;
  formatMessage: (line: { id: string; defaultMessage: string }) => string;
}

/** The language of the page that crashed: a public page's is its URL's, the app's is the reader's. */
function pageLocale(): Locale {
  const { locale, path } = splitLocale(window.location.pathname);
  return locale ?? (isPublicPath(path) ? DEFAULT_LOCALE : (readLocaleCookie() ?? DEFAULT_LOCALE));
}

/**
 * The text of a crash screen drawn outside IntlProvider (it may be what crashed): English at
 * once, then the page's language when its catalogue loads; a failed load leaves it English.
 * Plain lines only, with no values to fill in.
 */
export function useCrashText(): CrashText {
  const [loaded, setLoaded] = useState<{ locale: Locale; messages: Messages } | null>(null);
  useEffect(() => {
    const locale = pageLocale();
    if (locale === DEFAULT_LOCALE) return;
    let mounted = true;
    loadMessages(locale).then(
      (messages) => {
        if (mounted) setLoaded({ locale, messages });
      },
      () => undefined,
    );
    return () => {
      mounted = false;
    };
  }, []);
  return {
    locale: loaded?.locale ?? DEFAULT_LOCALE,
    formatMessage: ({ id, defaultMessage }) => loaded?.messages[id] ?? defaultMessage,
  };
}
