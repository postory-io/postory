"use client";

import { useAuth } from "@/hooks/useAuth";

/**
 * Whether the multi-account ("Add account") flow applies in this browser: it holds an
 * account to add another one to. Without one, `/login?addAccount=1` is an ordinary sign-in.
 *
 * Every user has it, up to MAX_ACCOUNTS.
 *
 * Reads AuthContext's `storedAccounts`, never localStorage directly, so it stays
 * false during SSR/first paint and can't cause a hydration mismatch.
 */
export function useCanAddAccount(): boolean {
  const { storedAccounts } = useAuth();
  return storedAccounts.length > 0;
}
