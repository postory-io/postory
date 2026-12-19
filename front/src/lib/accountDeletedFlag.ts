/**
 * The landing flag a self-deleted account leaves on: `logout` reloads the page
 * (to `/` or, when another stored account takes over, `/app`), which drops any
 * toast shown before it, so the landing carries `?deleted=1` and
 * AccountDeletedNotice shows "Account deleted." there once and strips it.
 *
 * The URL flag alone is forgeable (any link can carry `?deleted=1`), so
 * `logout` also leaves a one-time sessionStorage marker in the tab before the
 * reload; the notice shows only when both are present and clears both.
 */
export const ACCOUNT_DELETED_PARAM = "deleted";

const MARKER_KEY = "postory.account_deleted";

export function withAccountDeletedFlag(path: string): string {
  return `${path}${path.includes("?") ? "&" : "?"}${ACCOUNT_DELETED_PARAM}=1`;
}

/** Set by logout({ accountDeleted }) right before the landing reload. */
export function markAccountDeleted(): void {
  try {
    window.sessionStorage.setItem(MARKER_KEY, "1");
  } catch {
    // Storage blocked: the landing just shows no toast.
  }
}

/** Reads and clears the marker; true only after a real self-delete in this tab. */
export function takeAccountDeletedMarker(): boolean {
  try {
    const present = window.sessionStorage.getItem(MARKER_KEY) === "1";
    window.sessionStorage.removeItem(MARKER_KEY);
    return present;
  } catch {
    return false;
  }
}
