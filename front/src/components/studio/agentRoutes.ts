/**
 * The agent's routes, in one place: the start page where a chat begins and the
 * base its sessions live under. The chat panel shows on both and stays mounted
 * across them (`ProtectedLayoutClient`).
 */
export const START_PATH = "/app";
export const SESSION_BASE = "/studio";

/** `/app` itself, or any page under `/studio/` (a session). */
export function isAgentRoute(pathname: string | null | undefined): boolean {
  if (!pathname) return false;
  return pathname === START_PATH || pathname.startsWith(`${SESSION_BASE}/`);
}

/**
 * A Studio session page (`/studio/<id>`). Every read behind it is
 * `get_current_active_user`, so an unverified email cannot use it.
 * The Formatter (`/studio/format`), once the one `/studio` page an unverified
 * user could open, is gone: its URLs redirect to `/app`.
 */
export function isStudioSessionRoute(pathname: string | null | undefined): boolean {
  return !!pathname && pathname.startsWith(`${SESSION_BASE}/`);
}
