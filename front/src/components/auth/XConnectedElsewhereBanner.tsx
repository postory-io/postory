"use client";

import { useIntl } from "react-intl";

import type { SignInHint } from "@/services/api";

interface XConnectedElsewhereBannerProps {
  hint: SignInHint | null;
}

/** `/login?error=x_connected_elsewhere`: the X account is another Postory
 * account's connection; say how that account signs in. */
export function XConnectedElsewhereBanner({ hint }: XConnectedElsewhereBannerProps) {
  const intl = useIntl();
  const email = hint?.email_masked;
  let text: string;
  if (hint?.method === "google" && email) {
    text = intl.formatMessage(
      {
        id: "auth.x_elsewhere.google",
        defaultMessage:
          "This X account is connected to a Postory account that signs in with Google ({email}). Sign in with Google to use it.",
      },
      { email },
    );
  } else if (hint?.method === "email" && email) {
    text = intl.formatMessage(
      {
        id: "auth.x_elsewhere.email",
        defaultMessage:
          "This X account is connected to a Postory account that signs in with email ({email}). Sign in with your email and password.",
      },
      { email },
    );
  } else if (hint?.method === "x" && email) {
    text = intl.formatMessage(
      {
        id: "auth.x_elsewhere.x",
        defaultMessage:
          "This X account is connected to a Postory account that signs in with a different X account ({email}). Sign in with that X account.",
      },
      { email },
    );
  } else {
    text = intl.formatMessage({
      id: "auth.x_elsewhere.generic",
      defaultMessage:
        "This X account is connected to another Postory account. Sign in to that account to use it.",
    });
  }
  return (
    <div
      role="alert"
      data-testid="x-connected-elsewhere"
      data-method={hint?.method ?? "unknown"}
      className="rounded-xl border border-line2 border-l-2 border-l-spot-text bg-panel p-3 text-sm text-ink"
    >
      {text}
    </div>
  );
}
