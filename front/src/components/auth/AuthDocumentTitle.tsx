"use client";

import { usePathname } from "@/lib/i18n/usePathname";
import { useIntl } from "react-intl";

import { registerTabTitle } from "@/components/auth/registerMetadata";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";

/**
 * The browser-tab title of an auth page, in the reader's language — the same
 * fix made for signed-in pages (`AppDocumentTitle`).
 *
 * The server `metadata.title` of each route stays English, and `en` here
 * reproduces it exactly over the root template "%s | Postory": `login/page.tsx`,
 * `registerMetadata.ts`, `forgot-password/page.tsx`, `reset-password/layout.tsx`,
 * `verify-email/layout.tsx`. Change one, change the other.
 */
export function AuthDocumentTitle() {
  const pathname = usePathname();
  const intl = useIntl();
  let title: string | null = null;
  if (pathname === "/login") {
    title = intl.formatMessage({ id: "auth.page_title.login", defaultMessage: "Sign In to Postory | Postory" });
  } else if (pathname === "/register") {
    title = registerTabTitle(intl);
  } else if (pathname === "/forgot-password") {
    title = intl.formatMessage({ id: "auth.page_title.forgot_password", defaultMessage: "Forgot Password | Postory" });
  } else if (pathname === "/reset-password") {
    title = intl.formatMessage({ id: "auth.page_title.reset_password", defaultMessage: "Reset Password | Postory" });
  } else if (pathname === "/verify-email") {
    title = intl.formatMessage({ id: "auth.page_title.verify_email", defaultMessage: "Verify Email | Postory" });
  }
  return title ? <HoldTitle title={title} /> : null;
}

function HoldTitle({ title }: { title: string }) {
  useDocumentTitle(title);
  return null;
}
