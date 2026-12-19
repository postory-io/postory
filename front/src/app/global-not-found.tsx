import type { Metadata } from "next";

import RootLayout from "./[lang]/layout";
import NotFound from "./[lang]/not-found";
import { SITE_URL } from "@/edition/site";
import { DEFAULT_LOCALE } from "@/lib/i18n/config";

export const metadata: Metadata = {
  metadataBase: new URL(SITE_URL),
  title: "Page Not Found | Postory",
  robots: { index: false, follow: true },
};

/**
 * The 404 of a URL no route matches. Next serves this one file for every language, with
 * no layout around it, so it brings the root layout itself. Built once, in English; a
 * reader of another language gets theirs after mount, as on the blog (IntlProvider).
 */
export default function GlobalNotFound() {
  return (
    <RootLayout params={Promise.resolve({ lang: DEFAULT_LOCALE })}>
      <NotFound />
    </RootLayout>
  );
}
