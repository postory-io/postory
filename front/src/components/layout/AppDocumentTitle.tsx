"use client";

import { usePathname } from "@/lib/i18n/usePathname";
import { useIntl, type IntlShape, type MessageDescriptor } from "react-intl";

import { APP_NAV, SETTINGS_NAV, isNavItemActive } from "@/components/layout/app-nav";
import { SETTINGS_TABS, isSettingsTabOpen } from "@/components/settings/settingsTabs";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";

/** The pages off the rail, by path prefix, each with the name its own bar shows. */
const OTHER_PAGES: { prefix: string; label: MessageDescriptor }[] = [
  // A chat: the session page holds its own name over this once it loads (`ChatDocumentTitle`).
  { prefix: "/studio", label: { id: "studio.page.chat_title", defaultMessage: "Chat" } },
  { prefix: "/notifications", label: { id: "notifications.title", defaultMessage: "Notifications" } },
];

/** The page's name: a Settings section's own ("Billing"), else its rail item's label, else its own bar's; null off all. */
function pageLabel(pathname: string | null): MessageDescriptor | null {
  if (!pathname) return null;
  const section = SETTINGS_TABS.flat().find((tab) => isSettingsTabOpen(pathname, tab.href));
  if (section) return section.label;
  const nav = [...APP_NAV, SETTINGS_NAV].find((item) => isNavItemActive(item, pathname));
  if (nav) return nav.label;
  return OTHER_PAGES.find((p) => pathname === p.prefix || pathname.startsWith(p.prefix + "/"))?.label ?? null;
}

/** "Calendar | Postory" — a page's name over the brand, in the user's language. */
export function pageTitle(intl: IntlShape, page: string): string {
  return intl.formatMessage({ id: "app.page_title_named", defaultMessage: "{page} | Postory" }, { page });
}

/**
 * The browser-tab title of a signed-in page, in the user's language:
 * the page's own name — "Calendar | Postory", "AI Studio | Postory", "Settings |
 * Postory" — from the rail's labels by `usePathname()`, as `AuthDocumentTitle`
 * does for the auth pages. A page with no name keeps the
 * app's general title. The server layouts' English `metadata.title` stays for
 * the first paint; this holds the tab over it (`useDocumentTitle`).
 */
export function AppDocumentTitle() {
  const intl = useIntl();
  const label = pageLabel(usePathname());
  const title = label
    ? pageTitle(intl, intl.formatMessage(label))
    : intl.formatMessage({ id: "app.page_title", defaultMessage: "AI social media manager | Postory" });
  useDocumentTitle(title);
  return null;
}

/** A chat's tab: its name over the brand, held while the chat is shown. */
export function ChatDocumentTitle({ name }: { name: string }) {
  const intl = useIntl();
  useDocumentTitle(pageTitle(intl, name));
  return null;
}
