import { AppText } from "@/components/i18n/AppText";
import "@/app/app-utilities.css";

export { generateStaticParams } from "@/lib/i18n/buildEnglishOnly";

/**
 * The signed-in AI-apps screens (connections, consent, approval) are app UI:
 * they load every Tailwind utility (app-utilities.css) rather than add theirs
 * to globals.css, the stylesheet every public page's first paint waits on (
 * scripts/tailwind-public-sources.mjs). Its text is the app's: AppText.
 */
export default function AiAppsLayout({ children }: { children: React.ReactNode }) {
  return <AppText>{children}</AppText>;
}
