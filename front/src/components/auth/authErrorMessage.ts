import type { IntlShape } from "react-intl";

import { refusalText } from "@/lib/apiErrorText";
import { ApiError } from "@/services/api";
import { MAX_ACCOUNTS } from "@/services/storedAccounts";

/** Shown whenever a sign-in would exceed MAX_ACCOUNTS, in-page and on a redirect's return alike. */
export function accountCapText(intl: IntlShape): string {
  return intl.formatMessage(
    { id: "auth.add_account.cap", defaultMessage: "You can store up to {max} accounts in this browser. Log out of one first, then try again." },
    { max: MAX_ACCOUNTS },
  );
}

/**
 * The line an auth form shows for a failed request, in the reader's language.
 *
 * The back answers in English whatever the locale (429: "Rate limit exceeded
 * (5 per 1 minute). Please wait and try again."; 401 on login: "Invalid email
 * or password"), so those statuses map to catalogue text; another ApiError
 * reads as `refusalText` words it (English: its own detail), and anything else
 * is `fallback`.
 *
 * `credentials` marks a sign-in request, where a 401 means a wrong email or
 * password. `invalidToken` is the line for a request carrying an emailed token
 * (verify, reset): the back's 4xx there ("Invalid or expired verification
 * token", a 400 on a malformed link) means the link is spent or wrong.
 *
 * Register's 400 for a taken email (`services/auth.py`) is read by its code
 * `email_taken`, never by the words of its detail.
 */
const INVALID_TOKEN_STATUSES = new Set([400, 404, 410, 422]);

/** The back refused an emailed token: the link is spent, expired or wrong. */
export function isInvalidTokenError(err: unknown): boolean {
  return err instanceof ApiError && INVALID_TOKEN_STATUSES.has(err.status);
}

export function authErrorMessage(
  intl: IntlShape,
  err: unknown,
  fallback: string,
  { credentials = false, invalidToken }: { credentials?: boolean; invalidToken?: string } = {},
): string {
  if (!(err instanceof ApiError)) return fallback;
  if (err.status === 429) {
    return intl.formatMessage({
      id: "auth.error.rate_limited",
      defaultMessage: "Too many attempts. Wait a minute and try again.",
    });
  }
  if (credentials && err.status === 401) {
    return intl.formatMessage({
      id: "auth.error.invalid_credentials",
      defaultMessage: "Invalid email or password.",
    });
  }
  if (err.code === "owner_code_refused") {
    return intl.formatMessage({
      id: "auth.error.owner_code_refused",
      defaultMessage: "This setup code is not right. Copy it from the .env file on your server.",
    });
  }
  if (err.code === "mail_not_set_up") {
    return intl.formatMessage({
      id: "auth.error.mail_not_set_up",
      defaultMessage: "This server sends no email, so there is no reset link. Its administrator can set a new password on the server: see the README.",
    });
  }
  if (err.code === "email_taken") {
    return intl.formatMessage({
      id: "auth.error.email_taken",
      defaultMessage: "Email already registered",
    });
  }
  if (invalidToken && isInvalidTokenError(err)) return invalidToken;
  return refusalText(err, intl, err.detail || fallback, fallback);
}
