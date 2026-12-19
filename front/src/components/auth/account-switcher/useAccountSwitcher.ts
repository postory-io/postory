"use client";

import { useCallback, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { liftsAccountCap } from "@/edition/accountCap";
import { useAuth } from "@/hooks/useAuth";
import { useCanAddAccount } from "@/hooks/useCanAddAccount";
import {
  MAX_ACCOUNTS,
  type StoredAccount,
} from "@/services/storedAccounts";

/**
 * Shared state + computed values for the account switcher menu rendered
 * in both AppSidebar (in-app) and Header (marketing/public).
 *
 * Why a hook (not a single shared component)? The two shells render the
 * trigger button, the active-user row, and the trailing menu items
 * (Settings / Theme / Logout) very differently. The duplicated
 * parts are: (1) the "other accounts" list, (2) the "Add account" row,
 * (3) the remove-confirm dialog, and (4) the state behind them. This hook
 * + the three sibling components dedupe (1)–(4) without forcing both
 * shells into the same dropdown shape.
 */
export function useAccountSwitcher() {
  const { user, storedAccounts, switchAccount, removeAccount } = useAuth();
  const router = useRouter();

  // Controlled dropdown so we can close it before opening the confirm dialog.
  const [accountMenuOpen, setAccountMenuOpen] = useState(false);
  const [confirmRemoveId, setConfirmRemoveId] = useState<string | null>(null);

  // Other accounts = stored accounts minus the active one. Sorted by
  // addedAt so order is stable across renders.
  const otherAccounts: StoredAccount[] = useMemo(
    () =>
      storedAccounts
        .filter((a) => a.userId !== user?.id)
        .sort((a, b) => a.addedAt - b.addedAt),
    [storedAccounts, user?.id]
  );

  // Accounts that lift the cap lift it here too, as `exceedsAccountCap` does. A UX
  // guardrail, not a security boundary: nothing privileged hangs off it.
  const canAddAccount = useCanAddAccount();
  const isFull =
    storedAccounts.length >= MAX_ACCOUNTS && !liftsAccountCap(storedAccounts);

  const pendingRemoveAccount = useMemo(
    () => otherAccounts.find((a) => a.userId === confirmRemoveId) ?? null,
    [otherAccounts, confirmRemoveId]
  );

  const requestRemove = useCallback((userId: string) => {
    // Close the menu first so the dialog isn't trapped under the popover.
    setAccountMenuOpen(false);
    setConfirmRemoveId(userId);
  }, []);

  const cancelRemove = useCallback(() => setConfirmRemoveId(null), []);

  const confirmRemove = useCallback(() => {
    if (confirmRemoveId) removeAccount(confirmRemoveId);
    setConfirmRemoveId(null);
  }, [confirmRemoveId, removeAccount]);

  const openAddAccount = useCallback(() => {
    router.push("/login?addAccount=1");
  }, [router]);

  return {
    // dropdown state
    accountMenuOpen,
    setAccountMenuOpen,
    // computed
    otherAccounts,
    isFull,
    canAddAccount,
    // actions
    switchAccount,
    requestRemove,
    openAddAccount,
    // remove-confirm dialog
    confirmRemoveOpen: confirmRemoveId !== null,
    pendingRemoveAccount,
    cancelRemove,
    confirmRemove,
  };
}
