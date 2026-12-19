/**
 * `renderWithAuth(ui, { user })` — the most-used wrapper after the plain one.
 *
 * It renders a REAL `AuthContext.Provider` with a controllable value, so the
 * component under test exercises its real `useAuth()` call path. It does NOT
 * mount `AuthProvider`: that provider fetches `/api/auth/me`, reads
 * localStorage, and calls `window.location.assign` — all of which belong to
 * §26's tests of the provider itself, not to a component test that just needs
 * "a signed-in pro user".
 */
import type { ReactElement } from "react";

import { makeUser } from "../factories/user";
import { renderWith, type AuthOptions, type RenderWithOptions } from "./providers";

export function renderWithAuth(
  ui: ReactElement,
  options: AuthOptions & Omit<RenderWithOptions, "auth"> = {},
) {
  const { user, storedAccounts, isAuthenticated, isLoading, userStatus, login, loginWithGoogle,
    logout, switchAccount, removeAccount, refreshUser, ...renderOptions } = options;
  return renderWith(ui, {
    ...renderOptions,
    auth: {
      user: user === undefined ? makeUser() : user,
      storedAccounts,
      isAuthenticated,
      isLoading,
      userStatus,
      login,
      loginWithGoogle,
      logout,
      switchAccount,
      removeAccount,
      refreshUser,
    },
  });
}

/** Signed out. `isAuthenticated` false, `user` null, loading finished. */
export function renderAnonymous(
  ui: ReactElement,
  options: Omit<RenderWithOptions, "auth"> = {},
) {
  return renderWith(ui, { ...options, auth: { user: null } });
}

/** Still resolving the session — the pre-hydration branch of every gated UI. */
export function renderWhileAuthLoading(
  ui: ReactElement,
  options: Omit<RenderWithOptions, "auth"> = {},
) {
  return renderWith(ui, { ...options, auth: { user: null, isLoading: true } });
}
