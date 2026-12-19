"use client";

import { useContext, useEffect } from "react";

import { useAuth } from "@/hooks/useAuth";
import { isLocale } from "@/lib/i18n/config";
import { readLocaleCookie, writeLocaleCookie } from "@/lib/i18n/localeCookie";

import { ShowLanguageContext } from "./useSiteText";

/** The account whose language this page load already follows. */
let settledFor: string | null = null;

/**
 * The app opens in the account's saved language: on a new device, in a browser set to
 * another one, after switching accounts. An account that never chose follows its browser.
 *
 * Settled once per page load and account, when the account is first known: neither a change
 * made in another tab nor a second frame of the app (its settings) turns back what the reader
 * picked since. In place, never by a reload: the page may already hold a draft it has taken
 * out of storage.
 */
export function useAccountLanguage(): void {
  const { user } = useAuth();
  const show = useContext(ShowLanguageContext);

  useEffect(() => {
    if (!user || settledFor === user.id) return;
    settledFor = user.id;
    const saved = user.locale;
    if (!isLocale(saved)) return;
    if (readLocaleCookie() !== saved) writeLocaleCookie(saved);
    // Asked for even when it is the one shown: another may still be loading.
    void show(saved);
  }, [user, show]);
}
