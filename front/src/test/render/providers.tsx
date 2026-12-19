/**
 * Composable provider stack.
 *
 * The app-wide stack is ~10 deep and most components need NONE of it, so the
 * default `renderWithProviders` stays intl-only and everything else is opt-in.
 * `renderWith(ui, {...})` composes exactly the providers a test asks for, in the
 * app's own order.
 *
 * These providers are SEAMS, not subjects: §26 owns AuthContext's own behaviour.
 * Here they exist so the component under test can make its real `useAuth()` call.
 */
import { render, type RenderOptions, type RenderResult } from "@testing-library/react";
import type { ReactElement, ReactNode } from "react";
import { IntlProvider } from "react-intl";
import { vi } from "vitest";

import enMessages from "@/locales/en.json";
import { AuthContext, type AuthContextType } from "@/contexts/AuthContext";
import {
  ReferenceDataContext,
  type ReferenceDataContextType,
} from "@/contexts/ReferenceDataContext";
import type { TokenResponse, UserResponse } from "@/types/auth";
import type { AllReferences } from "@/types/reference";
import type { StoredAccount } from "@/services/storedAccounts";

import { makeReferenceData } from "../factories/reference";

export interface AuthOptions {
  user?: UserResponse | null;
  storedAccounts?: StoredAccount[];
  isAuthenticated?: boolean;
  isLoading?: boolean;
  userStatus?: AuthContextType["userStatus"];
  login?: AuthContextType["login"];
  loginWithGoogle?: AuthContextType["loginWithGoogle"];
  logout?: AuthContextType["logout"];
  switchAccount?: AuthContextType["switchAccount"];
  removeAccount?: AuthContextType["removeAccount"];
  refreshUser?: AuthContextType["refreshUser"];
}

/**
 * Build an `AuthContextType` with `vi.fn()` for every action, so a test can
 * assert "logout was called" without a provider re-implementation.
 * `isAuthenticated` defaults to `user !== null`, matching the real provider.
 */
export function makeAuthValue(options: AuthOptions = {}): AuthContextType {
  const user = options.user ?? null;
  const derivedStatus =
    options.userStatus ??
    (user && user.status !== "active"
      ? {
          type: user.status as "banned" | "suspended",
          reason: user.status_reason ?? "",
          subscriptionPaused: user.subscription_paused,
        }
      : null);
  return {
    user,
    isAuthenticated: options.isAuthenticated ?? user !== null,
    isLoading: options.isLoading ?? false,
    userStatus: derivedStatus,
    storedAccounts: options.storedAccounts ?? [],
    login: options.login ?? vi.fn(async (): Promise<TokenResponse> => ({ access_token: "test", token_type: "bearer" })),
    loginWithGoogle: options.loginWithGoogle ?? vi.fn(async (): Promise<TokenResponse> => ({ access_token: "test", token_type: "bearer" })),
    logout: options.logout ?? vi.fn(),
    switchAccount: options.switchAccount ?? vi.fn(),
    removeAccount: options.removeAccount ?? vi.fn(),
    refreshUser: options.refreshUser ?? vi.fn(async () => {}),
  };
}

export interface ReferenceDataOptions {
  data?: AllReferences | null;
  isLoading?: boolean;
  error?: string | null;
  refresh?: () => Promise<void>;
  reloadQuietly?: () => Promise<void>;
}

export function makeReferenceValue(options: ReferenceDataOptions = {}): ReferenceDataContextType {
  return {
    data: options.data === undefined ? makeReferenceData() : options.data,
    isLoading: options.isLoading ?? false,
    error: options.error ?? null,
    refresh: options.refresh ?? vi.fn(async () => {}),
    reloadQuietly: options.reloadQuietly ?? vi.fn(async () => {}),
  };
}

export interface RenderWithOptions extends Omit<RenderOptions, "wrapper"> {
  /** `true` for defaults, or an options object. Omit for no AuthProvider. */
  auth?: true | AuthOptions;
  referenceData?: true | ReferenceDataOptions;
  /** Extra wrappers applied INSIDE IntlProvider, outermost first. */
  wrappers?: ((props: { children: ReactNode }) => ReactElement)[];
}

/**
 * The real react-intl provider with the real `en.json`.
 *
 * `onError` throws: a missing translation key renders the raw id to the user,
 * which is a real bug, and this is the only place it gets caught. (The app's own
 * provider only warns.)
 */
export function IntlWrapper({ children }: { children: ReactNode }) {
  return (
    <IntlProvider
      locale="en"
      defaultLocale="en"
      messages={enMessages as Record<string, string>}
      onError={(err) => {
        throw err;
      }}
    >
      {children}
    </IntlProvider>
  );
}

export interface RenderWithResult extends RenderResult {
  auth: AuthContextType;
  referenceData: ReferenceDataContextType;
}

export function renderWith(ui: ReactElement, options: RenderWithOptions = {}): RenderWithResult {
  const { auth, referenceData, wrappers = [], ...renderOptions } = options;
  const authValue = makeAuthValue(auth === true ? {} : (auth ?? {}));
  const referenceValue = makeReferenceValue(
    referenceData === true ? {} : (referenceData ?? {}),
  );

  function Wrapper({ children }: { children: ReactNode }) {
    let tree = children;
    for (const W of [...wrappers].reverse()) tree = <W>{tree}</W>;
    if (referenceData !== undefined) {
      tree = (
        <ReferenceDataContext.Provider value={referenceValue}>{tree}</ReferenceDataContext.Provider>
      );
    }
    if (auth !== undefined) {
      tree = <AuthContext.Provider value={authValue}>{tree}</AuthContext.Provider>;
    }
    return <IntlWrapper>{tree}</IntlWrapper>;
  }

  return Object.assign(render(ui, { wrapper: Wrapper, ...renderOptions }), {
    auth: authValue,
    referenceData: referenceValue,
  });
}
