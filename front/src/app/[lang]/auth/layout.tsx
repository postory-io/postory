import type { Metadata } from "next";

import { AppText } from "@/components/i18n/AppText";
import "@/app/app-utilities.css";

export { generateStaticParams } from "@/lib/i18n/buildEnglishOnly";

export const metadata: Metadata = { robots: { index: false } };

/**
 * The Google and X sign-in callbacks: signed-in app UI, so they load every
 * Tailwind utility (app-utilities.css) rather than add theirs to globals.css,
 * the stylesheet every public page's first paint waits on (
 * scripts/tailwind-public-sources.mjs). Its text is the app's: AppText.
 */
export default function AuthCallbackLayout({ children }: { children: React.ReactNode }) {
  return <AppText>{children}</AppText>;
}
