/**
 * Multi-account storage in localStorage. Sits alongside the active `auth_token`
 * key and tracks every account the user has signed into in this browser, so the
 * sidebar/header dropdown can switch between them without re-logging in.
 *
 * The active token lives at localStorage["auth_token"] — see services/api.ts.
 * It is NOT mirrored to a cookie any more: the cookie rode along to product analytics on
 * every /ingest request. This module only manages the "remembered accounts"
 * list, which holds one token per account and is the reason a single XSS is
 * worth every session, not just the current one.
 */

import { liftsAccountCap } from "@/edition/accountCap";
import { safeLocalStorage } from "@/lib/safeStorage";

export const STORED_ACCOUNTS_KEY = "postory_accounts";
/** How many accounts one browser remembers (`edition/accountCap` may lift it).
 *  NOTE: this is a UX guardrail only, NOT a security boundary. A user can edit localStorage to bypass it; no privilege
 *  decision should ever depend on this cap. */
export const MAX_ACCOUNTS = 10;

export interface StoredAccount {
  userId: string;
  email: string;
  name: string | null;
  avatarUrl: string | null;
  token: string;
  /** ms epoch — used for stable ordering (oldest first). */
  addedAt: number;
  /** Mirrored from /me's `is_admin`, for `edition/accountCap` alone — NOT a
   *  privilege signal: the backend authorizes every request via the JWT. */
  isAdmin?: boolean;
}

function safeRead(): StoredAccount[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = safeLocalStorage.getItem(STORED_ACCOUNTS_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (a): a is StoredAccount =>
        !!a &&
        typeof a.userId === "string" &&
        typeof a.email === "string" &&
        typeof a.token === "string" &&
        typeof a.addedAt === "number"
    );
  } catch {
    return [];
  }
}

function write(accounts: StoredAccount[]): void {
  if (typeof window === "undefined") return;
  safeLocalStorage.setItem(STORED_ACCOUNTS_KEY, JSON.stringify(accounts));
}

export function listStoredAccounts(): StoredAccount[] {
  return safeRead();
}

export function getStoredAccount(userId: string): StoredAccount | null {
  return safeRead().find((a) => a.userId === userId) ?? null;
}

export function findStoredAccountByToken(token: string): StoredAccount | null {
  if (!token) return null;
  return safeRead().find((a) => a.token === token) ?? null;
}

/**
 * Add or update an account. If userId already exists, the entry is updated
 * in-place (preserves `addedAt`). Cap is NOT enforced here — callers who care
 * about the cap (the add-account login flow) should snapshot the list and
 * roll back if the post-login length exceeds MAX_ACCOUNTS.
 */
export function upsertStoredAccount(account: StoredAccount): StoredAccount[] {
  const list = safeRead();
  const idx = list.findIndex((a) => a.userId === account.userId);
  if (idx >= 0) {
    list[idx] = { ...list[idx], ...account, addedAt: list[idx].addedAt };
  } else {
    list.push(account);
  }
  write(list);
  return list;
}

/**
 * Swap a stored account's token in place, matched on the token it replaces.
 *
 * Changing a password revokes every token the account had, so the copy the
 * switcher holds for it is dead the moment the request returns. Without this,
 * changing your password on account A and then switching to it from account B
 * hands over a revoked token and bounces you to login — the switcher is the
 * only other place a token lives.
 *
 * No-op when the old token isn't one of ours, so calling it after a plain login
 * costs nothing.
 */
export function replaceStoredAccountToken(oldToken: string, newToken: string): void {
  if (!oldToken || !newToken || oldToken === newToken) return;
  const list = safeRead();
  const idx = list.findIndex((a) => a.token === oldToken);
  if (idx < 0) return;
  list[idx] = { ...list[idx], token: newToken };
  write(list);
}

export function removeStoredAccount(userId: string): StoredAccount[] {
  const list = safeRead().filter((a) => a.userId !== userId);
  write(list);
  return list;
}

export function clearStoredAccounts(): void {
  if (typeof window === "undefined") return;
  safeLocalStorage.removeItem(STORED_ACCOUNTS_KEY);
}

/** True iff the browser holds MAX_ACCOUNTS and its accounts do not lift the cap. */
export function isAccountsFull(): boolean {
  const list = safeRead();
  if (liftsAccountCap(list)) return false;
  return list.length >= MAX_ACCOUNTS;
}

/**
 * The add-account cap rule, given the list as it stood BEFORE the new sign-in.
 *
 * Shared by both add-account paths — the in-page one (`useAddAccountMode`) and
 * the full-page-redirect one ("Continue with X"), which cannot use the hook
 * because its snapshot has to survive a navigation. One copy so the two can't
 * disagree about who is allowed a second account.
 *
 * Re-adding an account that was already stored is never over cap, and accounts
 * that lift it (`edition/accountCap`), the new one among them, lift it. This is a UX guardrail, not a security
 * boundary: a user can edit localStorage, and the worst outcome is more of
 * their own accounts in their own browser.
 */
export function exceedsAccountCap(
  previousAccounts: StoredAccount[],
  newAccount: StoredAccount,
): boolean {
  const wasAlreadyStored = previousAccounts.some(
    (a) => a.userId === newAccount.userId,
  );
  return (
    !wasAlreadyStored &&
    !liftsAccountCap([...previousAccounts, newAccount]) &&
    previousAccounts.length >= MAX_ACCOUNTS
  );
}

/**
 * Replace the entire stored list. Used by the add-account rollback path to
 * restore a snapshot taken before login.
 */
export function setStoredAccounts(accounts: StoredAccount[]): void {
  write(accounts);
}
