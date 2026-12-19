/**
 * The one place the API base URL is computed.
 *
 * It uses the SAME expression as `src/services/api.ts` (`NEXT_PUBLIC_API_URL`
 * with a `http://localhost:5551` fallback), so handler URLs and the client can
 * never disagree — a mismatch shows up as MSW's "unhandled request" error,
 * which is loud but points at the wrong thing.
 */
export const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:5551";

/** `api("/api/posts")` -> "http://localhost:5551/api/posts". */
export function api(path: string): string {
  return `${API_BASE}${path}`;
}

/** Merge a partial override into a factory result, shallowly. */
export function withOverrides<T extends object>(base: T, overrides?: Partial<T>): T {
  return overrides ? { ...base, ...overrides } : base;
}
