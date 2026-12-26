import type { IntlShape } from "react-intl";

import { API_ERROR_LINES } from "@/lib/apiErrorCodes";
import { FileChangedError } from "@/lib/fileChanged";
import { ApiError, isApiNetworkFailure } from "@/services/api";
import { atHandle } from "@/lib/platformNames";

/** What these lines read of an intl: its language and its catalogue. */
type IntlLike = Pick<IntlShape, "locale" | "formatMessage">;

/** No answer of ours: a 5xx whose body is not our JSON (a proxy's page, a bare
 *  "Internal Server Error") or a request that never got an answer ("Failed to
 *  fetch"). Its text is never shown to a user. */
function isRawServerFailure(err: unknown): boolean {
  if (err instanceof ApiError) return err.status >= 500 && err.body === null;
  return isApiNetworkFailure(err) || err instanceof TypeError;
}

/** The server broke or was never reached: any 500 (its sentence is English
 *  only, or the crash handler's "Internal server error") and every raw failure. */
export function isServerFailure(err: unknown): boolean {
  return isRawServerFailure(err) || (err instanceof ApiError && err.status === 500);
}

/** Whether the reader gets the server's own sentences: they are written in English only. */
function readsEnglish(intl: Pick<IntlShape, "locale">): boolean {
  return intl.locale.toLowerCase().startsWith("en");
}

/**
 * A refusal's line where English shows `english` (what the server said): any other language reads
 * the refusal's known code, a lost session or a rate limit as its catalogue line, and everything
 * else as `fallback`, the failed action's own translated line. Never the server's English.
 */
export function refusalText(err: unknown, intl: IntlLike, english: string, fallback: string): string {
  if (!readsEnglish(intl)) return localizedRefusal(err, intl) ?? fallback;
  // A structured refusal's `detail` is its JSON, never a sentence: a caller that hands it over gets the refusal's line.
  if (err instanceof ApiError && err.detailData && english === err.detail) return knownOrServerText(err, intl) || fallback;
  return english;
}

/** The catalogue's line for a refusal, for a reader of another language; null when only its action can say it. */
function localizedRefusal(err: unknown, intl: IntlLike): string | null {
  if (!(err instanceof ApiError)) return null;
  const known = knownApiErrorText(err, intl);
  if (known) return known;
  return !err.detailData && (err.status === 401 || err.status === 429) ? statusText(err.status, intl) : null;
}

/**
 * The server's sentence for the user (`detail`), `fallback` when there is none or it broke; a
 * reader of another language gets the refusal's catalogue line, else `fallback`.
 */
export function apiErrorMessage(err: unknown, fallback: string, intl: IntlLike): string {
  if (isRawServerFailure(err)) return fallback;
  // A structured refusal's `detail` is its JSON, never a sentence.
  if (err instanceof ApiError) return refusalText(err, intl, (err.detailData ? knownOrServerText(err, intl) : err.detail) || fallback, fallback);
  if (err instanceof Error && err.message && readsEnglish(intl)) return err.message;
  return fallback;
}

/**
 * A failed action's toast line: `fallback` (the action's own "Couldn't …" line) when the
 * server broke or was never reached — never a raw "Internal Server Error" — else what
 * `apiErrorText` says in the app's language.
 */
export function failedActionText(err: unknown, intl: IntlLike, fallback: string): string {
  if (isServerFailure(err)) return fallback;
  // In another language the action's own line says more than "This can't be done right now."
  const plainRefusal = err instanceof ApiError && ![401, 403, 404, 409, 429].includes(err.status);
  if (plainRefusal && !readsEnglish(intl)) return localizedRefusal(err, intl) ?? fallback;
  return apiErrorText(err, intl) ?? fallback;
}

/** A picked file that changed before it was uploaded: what to do, in every language; undefined for any other error. */
export function fileChangedText(err: unknown, intl: Pick<IntlLike, "formatMessage">): string | undefined {
  return err instanceof FileChangedError
    ? intl.formatMessage({
        id: "api_error.file_changed",
        defaultMessage: "This file changed or is still being saved. Wait until it's ready, then choose it again.",
      })
    : undefined;
}

/**
 * The half of an API error a user should read, in the app's language — the line under a
 * "Couldn't …" toast.
 *
 * `ApiError.message` carries a "POST /api/publish-tasks/batch → 409: " prefix so product analytics groups
 * by request shape; in a toast that prefix is the loudest part of a sentence the user is supposed
 * to act on. `detail` is the server's own message, in English. So English reads that detail as
 * before; any other language reads a known error (by its machine `code`, never its words )
 * as its catalogue line and any other error as a localized line for its HTTP status —
 * never raw English. The API is unchanged: MCP and other clients still get `detail`.
 */
export function apiErrorText(err: unknown, intl: IntlLike): string | undefined {
  const english = readsEnglish(intl);
  const changed = fileChangedText(err, intl);
  if (changed) return changed;
  if (!(err instanceof ApiError)) {
    if (!(err instanceof Error)) return undefined;
    // A request that never got an answer: the browser's own words ("Failed to fetch") say nothing.
    return english && !isRawServerFailure(err)
      ? err.message
      : intl.formatMessage({
          id: "api_error.network",
          defaultMessage: "Couldn't reach Postory. Check your connection and try again.",
        });
  }
  // English reads the server's own sentence, as before; any other language its catalogue line.
  // A structured refusal's `detail` is its JSON, never a sentence: it reads its catalogue line
  // (or the server's `message`) in every language.
  if (english && !err.detailData) return err.detail;
  const known = knownApiErrorText(err, intl);
  if (known) return known;
  if (english) {
    const message = err.detailData?.message ?? err.detailData?.upgrade_message;
    if (typeof message === "string") return message;
  }
  return statusText(err.status, intl);
}

/**
 * A refusal whose server sentence says what to do (re-attach a file, shorten a part): English
 * reads that sentence — a structured one its `message`, never its JSON; any other language the
 * catalogue line of a known code. `undefined` when there is none: the caller's own line for the
 * failed action stands, never a generic status line and never English to another reader.
 */
export function knownOrServerText(err: unknown, intl: IntlLike): string | undefined {
  if (!readsEnglish(intl)) return localizedRefusal(err, intl) ?? undefined;
  if (!(err instanceof ApiError)) return err instanceof Error && err.message ? err.message : undefined;
  if (err.detailData) {
    const known = knownApiErrorText(err, intl);
    if (known) return known;
  }
  if (!err.detailData) return err.detail || undefined;
  const message = err.detailData.message ?? err.detailData.upgrade_message;
  return typeof message === "string" && message ? message : undefined;
}

/**
 * A 422's own sentence (the server says what it refused, e.g. which post setting), `undefined`
 * for any other failure — the line under a generic "Couldn't …" toast, which then stays as it was.
 */
export function refusalDetail(err: unknown, intl: IntlLike): string | undefined {
  return err instanceof ApiError && err.status === 422 ? knownOrServerText(err, intl) : undefined;
}

/**
 * The 409 raised when something already claims this (post, account) pair —
 * `back/app/services/publish/claims.py` and `publish/direct.AlreadyPublishing`, code `delivery_claimed`.
 */
export function isDeliveryClaimConflict(err: unknown): boolean {
  return err instanceof ApiError && err.code === "delivery_claimed";
}

/** The errors the server raises with a code (`back/app/services/coded_http_error.py`), each in the catalogue. */
function knownApiErrorText(err: ApiError, intl: IntlLike): string | null {
  switch (err.code) {
    // `delivery_rearm.reconnect_required`: the account's token is gone.
    case "reconnect_required": {
      const handle = err.body?.handle;
      const platform = err.body?.platform;
      return intl.formatMessage(
        { id: "api_error.reconnect_before_publishing", defaultMessage: "Reconnect {handle} before publishing" },
        { handle: typeof handle === "string" && handle ? atHandle(handle, typeof platform === "string" ? platform : null) : "" },
      );
    }
    case "delivery_claimed":
      return intl.formatMessage({
        id: "api_error.delivery_claimed",
        defaultMessage: "This post already has a delivery for that channel.",
      });
    // `delivery_rearm.require_removable`: the row is the record of parts already live.
    case "thread_part_live":
      return intl.formatMessage({
        id: "api_error.thread_part_live",
        defaultMessage: "Part of this thread is already live. Cancel it instead to keep the record.",
      });
    // `posts.guards.refuse_if_mid_publish`: a save, archive or delete waits a delivery out.
    case "delivery_publishing":
      return intl.formatMessage({
        id: "api_error.delivery_publishing",
        defaultMessage: "A delivery is publishing right now. Wait for it to finish, then try again.",
      });
    case "email_not_verified":
      return intl.formatMessage({ id: "api_error.email_not_verified", defaultMessage: "Verify your email first." });
    // The media library (`back/app/services/media_library.py`, `plan_limits/storage.py`).
    case "media_library_full":
      return intl.formatMessage({
        id: "api_error.media_library_full",
        defaultMessage: "Your media library is full. Get more space, or delete files you no longer need to make room.",
      });
    case "asset_in_use":
      return intl.formatMessage({
        id: "api_error.asset_in_use",
        defaultMessage: "Deleting this file removes it from the posts, elements and skills that use it.",
      });
    case "media_delete_failed":
      return intl.formatMessage({
        id: "api_error.media_delete_failed",
        defaultMessage: "The file couldn't be deleted from storage. It's still in your library: try again.",
      });
    default: {
      // The rest, for readers of another language; English reads the server's own words.
      const line = err.code && !readsEnglish(intl) ? API_ERROR_LINES[err.code] : undefined;
      return line ? intl.formatMessage(line) : null;
    }
  }
}

/** Any other error, by what its status says to the user. */
function statusText(status: number, intl: IntlLike): string {
  if (status === 401) {
    return intl.formatMessage({ id: "api_error.signed_out", defaultMessage: "Your session ended. Sign in again." });
  }
  if (status === 403) {
    return intl.formatMessage({ id: "api_error.forbidden", defaultMessage: "You don't have access to this." });
  }
  if (status === 404) {
    return intl.formatMessage({ id: "api_error.not_found", defaultMessage: "It's no longer there. Refresh the page." });
  }
  if (status === 409) {
    return intl.formatMessage({
      id: "api_error.conflict",
      defaultMessage: "It changed in the meantime. Refresh and try again.",
    });
  }
  if (status === 429) {
    return intl.formatMessage({ id: "api_error.rate_limited", defaultMessage: "Too many requests. Wait a minute and try again." });
  }
  if (status >= 500) {
    return intl.formatMessage({
      id: "api_error.server",
      defaultMessage: "Something went wrong on our side. Try again in a minute.",
    });
  }
  return intl.formatMessage({ id: "api_error.rejected", defaultMessage: "This can't be done right now." });
}
