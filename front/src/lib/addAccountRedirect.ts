import {
  getStoredAccount,
  listStoredAccounts,
  setStoredAccounts,
  upsertStoredAccount,
  type StoredAccount,
} from "@/services/storedAccounts";
import { clearAuthToken, getAuthToken, setAuthToken } from "@/services/api";
import { getMe } from "@/services/auth";

/**
 * Add-account state carried across a full-page OAuth redirect.
 *
 * `useAddAccountMode` snapshots into a React ref, which is fine for the Google
 * popup (the click and the result share a scope) but is gone by the time an X
 * sign-in comes back — that flow leaves the page entirely. sessionStorage keeps
 * it for exactly one tab and one round trip.
 *
 * Only `previousToken` truly needs saving: the account list lives in
 * localStorage and survives the navigation on its own, but it is mutated the
 * moment the new session loads, so it has to be captured BEFORE we leave.
 */
const KEY = "postory_add_account_redirect";
const SNAPSHOT_TTL_MS = 15 * 60 * 1000;

export interface AddAccountRedirectSnapshot {
  previousToken: string | null;
  previousAccounts: StoredAccount[];
  createdAt: number;
}

/** Capture the current browser state just before redirecting to the provider. */
export function stashAddAccountSnapshot(): void {
  if (typeof window === "undefined") return;
  try {
    window.sessionStorage.setItem(
      KEY,
      JSON.stringify({
        previousToken: getAuthToken(),
        previousAccounts: listStoredAccounts(),
        createdAt: Date.now(),
      }),
    );
  } catch {
    // Private mode / quota. Losing the snapshot only costs the cap check, and
    // failing the sign-in over it would be worse.
  }
}

/** Read and clear the snapshot. Single-use: a reload must not re-apply it. */
export function consumeAddAccountSnapshot(): AddAccountRedirectSnapshot | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.sessionStorage.getItem(KEY);
    window.sessionStorage.removeItem(KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (
      !parsed ||
      !Array.isArray(parsed.previousAccounts) ||
      typeof parsed.createdAt !== "number" ||
      Date.now() < parsed.createdAt ||
      Date.now() - parsed.createdAt > SNAPSHOT_TTL_MS
    ) {
      return null;
    }
    return parsed as AddAccountRedirectSnapshot;
  } catch {
    return null;
  }
}

/**
 * Whether an add-account redirect was started in this tab — the key is there,
 * however old. Read before clearing: a signed-in account whose snapshot outlived
 * its TTL is still mid add-account, never a stranger to offer sign-up to.
 */
export function hasAddAccountSnapshot(): boolean {
  if (typeof window === "undefined") return false;
  try {
    return window.sessionStorage.getItem(KEY) !== null;
  } catch {
    return false;
  }
}

/** Clear an abandoned redirect flow without applying its old browser state. */
export function clearAddAccountSnapshot(): void {
  if (typeof window === "undefined") return;
  try {
    window.sessionStorage.removeItem(KEY);
  } catch {
    // Storage unavailable means there is nothing reliable to clear.
  }
}

/**
 * Register the just-signed-in account in the switcher and return it.
 *
 * `AuthContext` normally does this when it loads `/me`, but the cap has to be
 * decided BEFORE we navigate — otherwise an over-cap account is already live in
 * the app by the time anyone notices. Returns null if `/me` fails, in which case
 * the caller should let the sign-in through rather than block on a bookkeeping
 * step.
 */
export async function storeAddedAccount(): Promise<StoredAccount | null> {
  const token = getAuthToken();
  if (!token) return null;
  try {
    const me = await getMe();
    const existing = getStoredAccount(me.id);
    const account: StoredAccount = {
      userId: me.id,
      email: me.email,
      name: me.name,
      avatarUrl: me.avatar_url,
      token,
      addedAt: existing?.addedAt ?? Date.now(),
      isAdmin: me.is_admin,
    };
    upsertStoredAccount(account);
    return account;
  } catch {
    return null;
  }
}

/**
 * Put the browser back the way it was before an over-cap sign-in: drop the
 * account we just stored and restore the previous active session.
 */
export function rollbackAddAccount(
  snapshot: AddAccountRedirectSnapshot,
): void {
  setStoredAccounts(snapshot.previousAccounts);
  if (snapshot.previousToken) setAuthToken(snapshot.previousToken);
  else clearAuthToken();
}

/**
 * The page's `?next` and `?ref`, carried across the X redirect the same way.
 *
 * The backend carries both through X's state, but when X refuses the sign-in
 * (a suspended account) `/auth/x/callback` offers email and Google sign-up, and
 * its URL has neither — without this the signup loses its source and deep link.
 * Same tab, same round trip, same TTL as the snapshot above.
 */
const SIGN_IN_CONTEXT_KEY = "postory_x_sign_in_context";

export interface XSignInContext {
  next: string | null;
  ref: string | null;
}

export function stashXSignInContext(context: XSignInContext): void {
  if (typeof window === "undefined") return;
  try {
    window.sessionStorage.setItem(
      SIGN_IN_CONTEXT_KEY,
      JSON.stringify({ ...context, createdAt: Date.now() }),
    );
  } catch {
    // Private mode / quota: losing it only costs the fallback sign-up its source.
  }
}

/** Read and clear the context. Single-use; stale or malformed reads as none. */
export function consumeXSignInContext(): XSignInContext | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.sessionStorage.getItem(SIGN_IN_CONTEXT_KEY);
    window.sessionStorage.removeItem(SIGN_IN_CONTEXT_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (
      !parsed ||
      typeof parsed.createdAt !== "number" ||
      Date.now() < parsed.createdAt ||
      Date.now() - parsed.createdAt > SNAPSHOT_TTL_MS
    ) {
      return null;
    }
    const text = (v: unknown) => (typeof v === "string" && v ? v : null);
    return { next: text(parsed.next), ref: text(parsed.ref) };
  } catch {
    return null;
  }
}
