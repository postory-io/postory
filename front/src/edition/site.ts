import { RUNTIME_CONFIG } from "./runtimeConfig";

/** Where this install answers (`FRONTEND_URL`, read when the server starts), without a closing slash. */
export const SITE_URL = RUNTIME_CONFIG.siteUrl;
/** Who answers this install's users (`SUPPORT_EMAIL`); empty: nobody is named. */
export const SUPPORT_EMAIL = RUNTIME_CONFIG.supportEmail;
/** The Postory project's Discord, where anyone who runs it asks and gets help. */
export const DISCORD_URL = "https://discord.gg/Yge4cR7Ser";
/** Our own hosts whose files a chat answer may load by itself (chatMediaPolicy.ts). */
export const OWN_MEDIA_HOSTS: readonly string[] = [SITE_URL, RUNTIME_CONFIG.mediaUrl]
  .flatMap((url) => (url ? [new URL(url).hostname] : []));
export const BLOCKED_EMAIL_DOMAINS: readonly string[] = [];
/** Named until the server says which bot it runs. */
export const TELEGRAM_BOT = "";
/** Where the product's setup guides are read: none here, so the screens give their steps in place. */
export const GUIDES_URL: string | null = null;
