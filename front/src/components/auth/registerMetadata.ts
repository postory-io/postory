import type { Metadata } from "next";
import type { IntlShape } from "react-intl";

/** /register's head. */
export const REGISTER_METADATA: Metadata = {
  title: "Sign up",
  description:
    "Create your Postory account: schedule your social media with AI and create posts, images and videos in one place.",
  alternates: { canonical: "/register" },
  robots: { index: false, follow: true },
};

/** /register's browser-tab title in the reader's language (`AuthDocumentTitle`): the title above over "%s | Postory". */
export function registerTabTitle(intl: IntlShape): string {
  return `${intl.formatMessage({ id: "auth.login.sign_up", defaultMessage: "Sign up" })} | Postory`;
}
