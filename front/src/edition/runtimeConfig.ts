/**
 * What differs from one installation to the next, read when the server starts rather than when the image is built,
 * so one image serves any address. The server reads its environment (the compose file passes these from .env); the
 * browser reads what the page wrote before any other script (RuntimeConfigScript.tsx).
 */
export interface RuntimeConfig {
  /** FRONTEND_URL, without a closing slash. */
  siteUrl: string;
  /** Where this installation's files are served from (R2_PUBLIC_URL). */
  mediaUrl: string;
  /** Who answers this installation's users; empty: nobody is named. */
  supportEmail: string;
  /** This installation's own sign-in apps at Google and X; empty: that way in is not offered. */
  googleClientId: string;
  xClientId: string;
}

declare global {
  interface Window {
    __POSTORY_CONFIG__?: Partial<RuntimeConfig>;
  }
}

function fromServer(): Partial<RuntimeConfig> {
  const env = process.env;
  return {
    siteUrl: env.SITE_URL,
    mediaUrl: env.MEDIA_URL,
    supportEmail: env.SUPPORT_EMAIL,
    googleClientId: env.GOOGLE_CLIENT_ID,
    xClientId: env.X_CLIENT_ID,
  };
}

/** A page Next draws wholly in the browser (an error shell) ran no boot script: the address is where it stands. */
const given: Partial<RuntimeConfig> =
  typeof window === "undefined" ? fromServer() : (window.__POSTORY_CONFIG__ ?? { siteUrl: window.location.origin });

export const RUNTIME_CONFIG: RuntimeConfig = {
  siteUrl: (given.siteUrl || "http://localhost:3000").replace(/\/+$/, ""),
  mediaUrl: given.mediaUrl || "",
  supportEmail: given.supportEmail || "",
  googleClientId: given.googleClientId || "",
  xClientId: given.xClientId || "",
};
