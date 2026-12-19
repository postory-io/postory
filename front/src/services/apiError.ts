/**
 * `ApiError` and the helpers that read or build its detail.
 *
 * Moved out of `api.ts` unchanged; consumers keep importing `ApiError` and
 * `errorBody` from `@/services/api`, which re-exports them. Imports nothing, so
 * `apiEvents.ts` can depend on it without a cycle through `./api`.
 */

/**
 * Custom error class for API errors with typed response
 */
export class ApiError extends Error {
  status: number;
  detail: string;
  detailData: Record<string, unknown> | null;
  /**
   * The server's machine code for this refusal — what a client branches on or translates by,
   * never the words of `detail`. Read from the body (`{"detail": "…", "code": …}`,
   * `back/app/services/coded_http_error.py`) or from a structured `detail` object.
   */
  code: string | null;
  /** The whole JSON error body (the named fields beside `code`, e.g. `handle`), or null. */
  body: Record<string, unknown> | null;
  endpoint?: string;
  method?: string;

  constructor(
    status: number,
    detail: string | Record<string, unknown>,
    request?: { endpoint?: string; method?: string; body?: unknown },
  ) {
    const detailStr = typeof detail === "string" ? detail : JSON.stringify(detail);
    // Include method + endpoint + status in .message so product analytics Error Tracking
    // groups by request shape instead of collapsing every failure into the
    // generic "An error occurred" fallback.
    const prefix =
      request?.method && request?.endpoint
        ? `${request.method} ${request.endpoint} → ${status}: `
        : `${status}: `;
    super(`${prefix}${detailStr}`);
    this.name = "ApiError";
    this.status = status;
    this.detail = detailStr;
    this.detailData = typeof detail === "object" ? detail : null;
    const body = request?.body;
    this.body = typeof body === "object" && body !== null && !Array.isArray(body) ? (body as Record<string, unknown>) : null;
    const code = this.body?.code ?? this.detailData?.code;
    this.code = typeof code === "string" ? code : null;
    this.endpoint = request?.endpoint;
    this.method = request?.method;
  }
}

/**
 * The backend's refusal for an account whose email is not verified — 401 from
 * `get_current_active_user`, 403 from login — by its code.
 */
export function isEmailNotVerified(err: unknown): boolean {
  return err instanceof ApiError && err.code === "email_not_verified";
}

/** The JSON envelope of a rejected request, or null for anything that isn't one. */
export function errorBody(e: unknown): Record<string, unknown> | null {
  if (e instanceof ApiError) return e.detailData;
  return null;
}

/**
 * Extract a human-readable error message from API error responses.
 * Handles FastAPI validation errors (array of {msg, loc, ...}) and plain strings/objects.
 */
export function extractErrorDetail(rawDetail: unknown): string | Record<string, unknown> {
  // FastAPI validation errors: [{msg: "...", loc: [...], ...}]
  if (Array.isArray(rawDetail) && rawDetail.length > 0) {
    const messages = rawDetail
      .map((e) => (typeof e === "object" && e !== null && "msg" in e ? String(e.msg) : null))
      .filter(Boolean)
    if (messages.length > 0) return messages.join("; ")
  }
  if (typeof rawDetail === "string" && !rawDetail.includes("<!DOCTYPE") && !rawDetail.includes("<html")) {
    return rawDetail
  }
  if (typeof rawDetail === "object" && rawDetail !== null) {
    return rawDetail as Record<string, unknown>
  }
  return "An error occurred"
}
