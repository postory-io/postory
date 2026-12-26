import { AppText } from "@/components/i18n/AppText";
import "@/app/app-utilities.css";

/**
 * A shared chat renders the app's own chat (MessageList and what it imports), so
 * it loads every Tailwind utility (app-utilities.css) rather than add the chat's to
 * globals.css, the stylesheet every public page's first paint waits on (
 * scripts/tailwind-public-sources.mjs). Its text is the app's: AppText.
 */
export default function ShareLayout({ children }: { children: React.ReactNode }) {
  return <AppText>{children}</AppText>;
}
