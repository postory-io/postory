/**
 * The X sign-in code this tab already sent to the backend.
 *
 * An X authorization code is single-use, but the callback URL that carries it
 * stays in the address bar: a reload, a Back, or AuthContext's cross-tab reload
 * (another tab signed in) mounts the callback page fresh and would POST the
 * spent code again — a certain 400, a false `x_login_failed` and an error card
 * in a browser that may already be signed in. sessionStorage
 * scopes the memory to this one tab.
 */
const KEY = "x_login_code_spent";

/** Remember `code` as sent; call right before exchanging it. */
export function markXLoginCodeSpent(code: string): void {
  try {
    window.sessionStorage.setItem(KEY, code);
  } catch {
    // Storage unavailable (Safari private mode): a reload re-posts, as before.
  }
}

/** Whether this tab already sent `code`. */
export function isXLoginCodeSpent(code: string): boolean {
  try {
    return window.sessionStorage.getItem(KEY) === code;
  } catch {
    return false;
  }
}
