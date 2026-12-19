"use client";

import { useContext } from "react";
import { AuthContext, type AuthContextType } from "@/contexts/AuthContext";

/**
 * The snapshot a mounted `AuthProvider` produces on the server, reproduced for
 * the case where the context is somehow missing during SSR.
 *
 * This is not a guess at a safe default — it is the *only* state the real
 * provider can be in while rendering on the server. `AuthProvider` starts at
 * `user: null` / `isLoading: true` and every path that sets a user reads
 * `localStorage`, which does not exist there. So a server render is always
 * signed-out-and-loading, whether the provider is present or not.
 *
 * The mutators are unreachable during SSR (nothing dispatches an event before
 * hydration), so they are inert rather than throwing.
 */
const SERVER_SIGNED_OUT: AuthContextType = {
  user: null,
  isAuthenticated: false,
  isLoading: true,
  userStatus: null,
  storedAccounts: [],
  login: () => Promise.reject(new Error("login called during SSR")),
  loginWithGoogle: () => Promise.reject(new Error("loginWithGoogle called during SSR")),
  logout: () => {},
  switchAccount: () => {},
  removeAccount: () => {},
  refreshUser: () => Promise.resolve(),
};

/**
 * Hook to access authentication context.
 *
 * Must be used within an AuthProvider — on the client, where a missing
 * provider is a wiring bug worth failing loudly on, and where the contract
 * test (`providerContracts.test.tsx`) pins that behaviour.
 *
 * On the **server** a missing provider throws nothing. The header's nav is a
 * client component that calls this only to choose between the signed-in and
 * signed-out links, and twice a bot's POST to `/` rendered it
 * with the context absent — turning a nav-link decision into a 500 on the
 * landing page (nginx logged the pair; product analytics never saw them, SSR crashes
 * don't reach the browser SDK). The trigger was never reproduced in 65
 * requests, so this does not claim to fix it; it removes the blast radius,
 * and it does so without inventing behaviour, because `SERVER_SIGNED_OUT` is
 * what the provider itself renders on the server.
 */
export function useAuth(): AuthContextType {
  const context = useContext(AuthContext);

  if (context === undefined) {
    if (typeof window === "undefined") return SERVER_SIGNED_OUT;
    throw new Error("useAuth must be used within an AuthProvider");
  }

  return context;
}
