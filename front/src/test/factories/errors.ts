/**
 * Error-response builders for MSW.
 *
 * These return `HttpResponse` objects, not bodies — the point is that the REAL
 * `apiRequest` classification (`isLimitError`, `notifyXReauth`, the 502 retry)
 * runs against the exact status + body the backend sends. Nothing here is
 * mocked at the module seam.
 *
 * The limit-error CODES are read from `back/contracts/limit_error_codes.json`,
 * never from a copy in a test file.
 */
import { HttpResponse } from "msw";

import type { LimitErrorDetail } from "@/services/api";

import { limitDetail } from "@/test/factories/usage";
import { readContract } from "../support/backend";

/**
 * The backend's own list of structured limit codes.
 * Throws when `back/` is not mounted (the `front` container) — wrap parity
 * assertions in `describeCrossStack` from `@/test/support/backend`.
 */
export function limitErrorCodes(): string[] {
  return readContract<string[]>("limit_error_codes");
}

/**
 * A structured plan-limit error. 429 for quota codes, 403 for `feature_locked`
 * — the two statuses the app-wide dialog listens on.
 */
export function limitError(
  code: LimitErrorDetail["code"] = "credit_limit",
  extra: Partial<LimitErrorDetail> = {},
  status?: number,
) {
  const detail = limitDetail({ code, ...extra });
  return HttpResponse.json(
    { detail },
    { status: status ?? (code === "feature_locked" ? 403 : 429) },
  );
}

/** X still on OAuth 1.0a — a 409 that must open the reconnect modal. */
export function xReauthError() {
  return HttpResponse.json(
    { detail: { code: "x_reauth_required", message: "Reconnect your X account" } },
    { status: 409 },
  );
}

/** FastAPI's 422 body: `detail` is an ARRAY of per-field errors, not a string. */
export function fastapiValidationError(
  fields: Record<string, string> = { content: "Field required" },
) {
  return HttpResponse.json(
    {
      detail: Object.entries(fields).map(([field, msg]) => ({
        type: "value_error",
        loc: ["body", field],
        msg,
        input: null,
      })),
    },
    { status: 422 },
  );
}

/**
 * nginx's bare 502 — an HTML body, no JSON. `apiRequest` retries idempotent
 * GETs on 502/503/504 after 700 ms; a JSON body here would not reproduce the
 * real parse path.
 */
export function nginxBadGateway(status: 502 | 503 | 504 = 502) {
  const title = status === 502 ? "502 Bad Gateway" : status === 503 ? "503 Service Unavailable" : "504 Gateway Time-out";
  return new HttpResponse(
    `<html>\r\n<head><title>${title}</title></head>\r\n<body>\r\n<center><h1>${title}</h1></center>\r\n<hr><center>nginx</center>\r\n</body>\r\n</html>\r\n`,
    { status, headers: { "Content-Type": "text/html" } },
  );
}

/** A plain-string 4xx `detail` — the ordinary, unstructured failure shape. */
export function plainDetailError(message: string, status = 400) {
  return HttpResponse.json({ detail: message }, { status });
}

/** 401 — expired/absent token. `apiRequest` clears the token and redirects. */
export function unauthorizedError(message = "Not authenticated") {
  return HttpResponse.json({ detail: message }, { status: 401 });
}

/** A banned/suspended 403 — `detail` is an OBJECT but carries no `code`, so it
 *  must NOT be classified as a limit error. This is the negative case for
 *  `isLimitErrorDetail`. */
export function accountBlockedError(
  type: "banned" | "suspended" = "banned",
  reason = "Terms violation",
) {
  return HttpResponse.json({ detail: { type, reason } }, { status: 403 });
}

/** A real application 500 — deliberately NOT retried by apiRequest. */
export function serverError(message = "Internal Server Error") {
  return HttpResponse.json({ detail: message }, { status: 500 });
}

/** A network-level failure (offline, DNS, TLS) — rejects, never responds. */
export function networkError(): never {
  return HttpResponse.error() as never;
}
