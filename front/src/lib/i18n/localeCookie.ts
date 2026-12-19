import { isLocale, LOCALE_COOKIE, OTHER_SCRIPT, type Locale } from "./config";

/** The reader's saved language, null when none is saved (or cookies are off). Browser only. */
export function readLocaleCookie(): Locale | null {
  if (typeof document === "undefined") return null;
  const value = document.cookie.match(new RegExp(`(?:^|; )${LOCALE_COOKIE}=([^;]*)`))?.[1];
  return isLocale(value) ? value : null;
}

/** Remembers the reader's language in this browser for a year. */
export function writeLocaleCookie(locale: Locale): void {
  const secure = window.location.protocol === "https:" ? "; Secure" : "";
  document.cookie = `${LOCALE_COOKIE}=${locale}; Path=/; Max-Age=31536000; SameSite=Lax${secure}`;
}

/** The first of the browser's own languages we have, null when it has none of them. Browser only. */
export function browserLocale(): Locale | null {
  if (typeof navigator === "undefined") return null;
  const ours = (navigator.languages ?? [navigator.language]).map((l) => l.toLowerCase()).filter((l) => !new RegExp(OTHER_SCRIPT).test(l));
  return ours.map((l) => l.split("-")[0]).find(isLocale) ?? null;
}
