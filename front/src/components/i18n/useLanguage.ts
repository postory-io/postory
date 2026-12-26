"use client";

import { useContext, useState } from "react";
import { useIntl } from "react-intl";
import analytics from "@/lib/analytics";
import { toast } from "sonner";

import { useAuth } from "@/hooks/useAuth";
import type { Locale } from "@/lib/i18n/config";
import { writeLocaleCookie } from "@/lib/i18n/localeCookie";
import { usePathname } from "@/lib/i18n/usePathname";
import { failedActionText } from "@/lib/apiErrorText";
import { getAuthToken, markFullPageNavigation } from "@/services/api";
import { updateProfile } from "@/services/auth";

import { usePageHref } from "./PageLanguages";
import { ShowLanguageContext, useLocale } from "./useSiteText";

/**
 * The reader's language and the one way to change it: the switcher and Settings both use it.
 * It is remembered in this browser, saved to the account of a signed-in user (their other
 * devices follow), and the page turns to it: one that has that language opens at its URL,
 * any other is redrawn in place, with what was typed in it.
 */
export function useLanguage() {
  const intl = useIntl();
  const locale = useLocale();
  const pageHref = usePageHref(usePathname());
  const show = useContext(ShowLanguageContext);
  const { user, isLoading, refreshUser } = useAuth();
  const [pending, setPending] = useState<Locale | null>(null);

  const pick = async (next: Locale) => {
    // An unverified account saves nothing yet (401): the browser remembers until then. While
    // the account is still loading its token says there is one to save to.
    const account = user ? user.is_email_verified : isLoading && Boolean(getAuthToken());
    // On an English article the interface can be in a language the article has too: picking it still opens it.
    const href = pageHref(next);
    const opens = href !== null && href !== window.location.pathname;
    // The language already shown is a choice too, when the account holds another or none.
    if (pending || (next === locale && !opens && (!account || user?.locale === next))) return;
    setPending(next);
    if (account) {
      try {
        await updateProfile({ locale: next });
        await refreshUser();
      } catch (error) {
        if (user) {
          setPending(null);
          toast.error(
            failedActionText(error, intl, intl.formatMessage({ id: "language.save_failed", defaultMessage: "Couldn't change the language. Try again." })),
          );
          return;
        }
      }
    }
    writeLocaleCookie(next);
    if (next === locale && !opens) {
      setPending(null);
      return;
    }
    if (next !== locale) analytics.capture("language_changed", { from: locale, to: next });
    if (opens) {
      const { search, hash } = window.location;
      markFullPageNavigation();
      window.location.assign(`${href}${search}${hash}`);
      return;
    }
    await show(next);
    setPending(null);
  };

  return { locale, pending, pick };
}
