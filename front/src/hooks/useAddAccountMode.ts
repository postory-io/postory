"use client";

import { useCallback, useRef } from "react";
import { useSearchParams } from "next/navigation";
import { useAuth } from "@/hooks/useAuth";
import { useCanAddAccount } from "@/hooks/useCanAddAccount";
import { getAuthToken, setAuthToken } from "@/services/api";
import {
  exceedsAccountCap,
  findStoredAccountByToken,
  listStoredAccounts,
  removeStoredAccount,
  setStoredAccounts,
  type StoredAccount,
} from "@/services/storedAccounts";

/**
 * Helpers for the add-account login/register flow (`/login?addAccount=1`).
 *
 * Email flow:
 *
 *   const { snapshot, finalize } = useAddAccountMode();
 *   const snap = snapshot();              // before triggering auth
 *   try {
 *     await login(...);
 *     await finalize(snap);               // throws AddAccountCapError if over limit
 *     window.location.assign("/app");
 *   } catch (e) { ... }
 *
 * Google flow (the click→popup→success callbacks cross scopes, so the snapshot
 * lives inside the hook on a ref):
 *
 *   const { captureGoogleSnapshot, finalizeGoogle } = useAddAccountMode();
 *   onStart={captureGoogleSnapshot}
 *   onSuccess={async () => { await finalizeGoogle(); navigate(); }}
 */
export class AddAccountCapError extends Error {
  constructor() {
    // Never shown: the forms word it (`accountCapText`).
    super("stored account cap exceeded");
    this.name = "AddAccountCapError";
  }
}

export interface AddAccountSnapshot {
  previousToken: string | null;
  previousAccounts: StoredAccount[];
}

export function useAddAccountMode() {
  const searchParams = useSearchParams();
  const { refreshUser } = useAuth();
  // With no account in this browser `?addAccount=1` is an ordinary sign-in
  // (see `useCanAddAccount`).
  const canAddAccount = useCanAddAccount();
  const isAddAccountMode =
    searchParams.get("addAccount") === "1" && canAddAccount;

  // Snapshot for the Google flow lives here so the inner hook owns it —
  // callers can't accidentally skip it and silently disable the cap check.
  const googleSnapRef = useRef<AddAccountSnapshot | null>(null);

  const snapshot = useCallback((): AddAccountSnapshot => {
    return {
      previousToken: getAuthToken(),
      previousAccounts: listStoredAccounts(),
    };
  }, []);

  /**
   * Core finalize step. Awaits `refreshUser()` after rollback so the
   * AuthContext user state is restored before the caller continues.
   */
  const finalize = useCallback(
    async (snap: AddAccountSnapshot) => {
      if (!isAddAccountMode) return;

      const newToken = getAuthToken();
      const newAccount = newToken
        ? findStoredAccountByToken(newToken)
        : null;
      if (!newAccount) return; // shouldn't happen — handleUserData upserts

      if (!exceedsAccountCap(snap.previousAccounts, newAccount)) return;

      // Roll back: remove the just-added account, restore previous list
      // and active token. AuthContext.user was just set to the new account
      // by login(); await refreshUser() so it's repopulated from the
      // restored token before we throw and the caller renders the error.
      removeStoredAccount(newAccount.userId);
      setStoredAccounts(snap.previousAccounts);
      if (snap.previousToken) {
        setAuthToken(snap.previousToken);
      }
      try {
        await refreshUser();
      } catch {
        // refreshUser handles its own errors; failing here shouldn't block
        // the cap error from being surfaced.
      }

      throw new AddAccountCapError();
    },
    [isAddAccountMode, refreshUser]
  );

  /**
   * Capture a snapshot synchronously when the user clicks the Google
   * button — by the time onSuccess fires, AuthContext has already mutated
   * the stored-accounts list, so a snapshot taken there is useless.
   */
  const captureGoogleSnapshot = useCallback(() => {
    googleSnapRef.current = snapshot();
  }, [snapshot]);

  /**
   * Finalize the Google flow using the snapshot captured at click time.
   * If no snapshot was captured (caller forgot `onStart`), the call
   * no-ops with a console warning rather than silently failing the cap
   * check — the developer should wire `onStart`.
   */
  const finalizeGoogle = useCallback(async () => {
    const snap = googleSnapRef.current;
    googleSnapRef.current = null;
    if (!snap) {
      if (process.env.NODE_ENV !== "production") {
        console.warn(
          "[useAddAccountMode] finalizeGoogle called without captureGoogleSnapshot — cap check skipped."
        );
      }
      return;
    }
    await finalize(snap);
  }, [finalize]);

  return {
    isAddAccountMode,
    snapshot,
    finalize,
    captureGoogleSnapshot,
    finalizeGoogle,
  };
}
