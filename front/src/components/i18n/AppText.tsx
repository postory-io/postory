"use client";

import { useContext, useEffect, useMemo, type ReactNode } from "react";
import { IntlProvider as ReactIntlProvider } from "react-intl";

import { onIntlError, PageTextContext } from "@/components/IntlProvider";
import { DEFAULT_LOCALE, intlLocale } from "@/lib/i18n/config";
import enMessages from "@/locales/en.json";

import { useLocale } from "./useSiteText";

/**
 * The whole English catalogue, under the page's language: every layout of the app stands in it, and
 * no public page imports it (145 KB of text a visitor from search would download and never read).
 * It arrives with the layout's own code, never by a request of its own, so an app page is not drawn
 * without its words. A new page outside `edition/publicRoots.ts` needs it: AppText.pages.test.ts.
 */
export function AppText({ children }: { children: ReactNode }) {
  const locale = useLocale();
  const { own, addEnglish } = useContext(PageTextContext);
  const messages = useMemo(() => (locale === DEFAULT_LOCALE ? enMessages : { ...enMessages, ...own }), [locale, own]);

  useEffect(() => addEnglish(enMessages), [addEnglish]);

  return (
    <ReactIntlProvider locale={intlLocale(locale)} messages={messages} defaultLocale={DEFAULT_LOCALE} onError={onIntlError}>
      {children}
    </ReactIntlProvider>
  );
}
