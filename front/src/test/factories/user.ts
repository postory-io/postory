/**
 * User / auth factories.
 *
 * `makeUser` mirrors `UserResponse` (back/app/schemas/auth.py) field for field,
 * so a component that reads a field the backend does not send fails here rather
 * than in production.
 */
import type { LocalAiProvider, UserResponse } from "@/types/auth";
import { STORED_ACCOUNTS_KEY, type StoredAccount } from "@/services/storedAccounts";

import { backendIso, AT_DATE } from "../support/time";
import { uuid } from "../support/ids";

/** `UserResponse.local_ai_providers` on a local install today (`back/app/services/llm/local_ai_contracts.py`). */
export const LOCAL_AI_PROVIDERS: LocalAiProvider[] = [
  { key: "claude", name: "Claude", capabilities: ["chat", "search"], description: "Chat, post writing and web search." },
  { key: "codex", name: "Codex", capabilities: ["chat", "search", "image"], description: "Chat, web search and pictures." },
];

/** A user on a local install with local AI available, its providers listed and `flags` on. */
export function makeLocalAiUser(flags: Partial<Record<string, boolean>> = {}, overrides: Partial<UserResponse> = {}): UserResponse {
  return makeUser({ local_ai_available: true, local_ai_providers: LOCAL_AI_PROVIDERS, local_subscriptions: flags, ...overrides });
}

export function makeUser(overrides: Partial<UserResponse> = {}): UserResponse {
  const id = overrides.id ?? uuid();
  return {
    id,
    email: `user-${id.slice(0, 8)}@test.postory`,
    name: "Test User",
    avatar_url: null,
    is_email_verified: true,
    is_admin: false,
    is_app_reviewer: false,
    has_password: true,
    has_connectors: false,
    status: "active",
    status_reason: null,
    plan: "free",
    plan_source: "system",
    plan_started_at: backendIso(AT_DATE),
    subscription_paused: false,
    subscription_status: null,
    past_due_since: null,
    created_at: backendIso(AT_DATE),
    updated_at: backendIso(AT_DATE),
    onboarding_checklist: null,
    onboarding_completed_at: null,
    ...overrides,
  };
}

/** §32 spells it `userFixture`. Same builder. */
export const userFixture = makeUser;

export function makePaidUser(plan = "pro", overrides: Partial<UserResponse> = {}): UserResponse {
  return makeUser({ plan, plan_source: "stripe", has_connectors: true, ...overrides });
}

export function makeAdminUser(overrides: Partial<UserResponse> = {}): UserResponse {
  return makeUser({ is_admin: true, plan: "max", ...overrides });
}

/**
 * Read-only: a subscription ended and nothing replaced it.
 *
 * Unreachable in production while the free tier is on — the backend never emits
 * `lapsed` — but the fixture stays, because every read-only banner and gate is
 * still wired up for subscription-only mode and this is what exercises them.
 *
 * `access_state` is the ONLY field a UI may branch on (see `lib/access.ts`);
 * the subscription status is set alongside it purely so the fixture is a state the
 * backend can actually produce. Note that `makeUser()` deliberately leaves the
 * access fields unset — that is the pre-rollout response shape, which
 * `accessState()` degrades to "active" rather than locking a paying user out.
 */
export function makeLapsedUser(overrides: Partial<UserResponse> = {}): UserResponse {
  return makeUser({
    access_state: "lapsed",
    subscription_status: "canceled",
    ...overrides,
  });
}

/** The payment provider reports `trialing`: a subscription made by hand there
 *  can be one, and it must read as access. */
export function makeTrialingUser(overrides: Partial<UserResponse> = {}): UserResponse {
  return makeUser({
    plan: "creator",
    plan_source: "stripe",
    access_state: "trialing",
    subscription_status: "trialing",
    ...overrides,
  });
}

/** A blocked account — `userStatus` in AuthContext is derived from these two. */
export function makeBannedUser(overrides: Partial<UserResponse> = {}): UserResponse {
  return makeUser({
    status: "banned",
    status_reason: "Terms violation",
    subscription_paused: true,
    ...overrides,
  });
}

export function makeSuspendedUser(overrides: Partial<UserResponse> = {}): UserResponse {
  return makeUser({ status: "suspended", status_reason: "Payment dispute", ...overrides });
}

/* ------------------------------------------------------------------ *
 * Multi-account browser state
 * ------------------------------------------------------------------ */

export function makeStoredAccount(overrides: Partial<StoredAccount> = {}): StoredAccount {
  const userId = overrides.userId ?? uuid();
  return {
    userId,
    email: `user-${userId.slice(0, 8)}@test.postory`,
    name: "Test User",
    avatarUrl: null,
    token: `token-${userId.slice(0, 8)}`,
    addedAt: AT_DATE.getTime(),
    isAdmin: false,
    ...overrides,
  };
}

/** §32 spells it `storedAccountFixture`. */
export const storedAccountFixture = makeStoredAccount;

/**
 * Declare the browser's whole auth state in one call: writes the
 * `postory_accounts` list AND the active `auth_token`, which is what
 * `AuthContext` reads on mount. `activeUserId` defaults to the first account;
 * pass `null` to seed a remembered-but-signed-out browser.
 */
export function seedStoredAccounts(
  accounts: StoredAccount[],
  activeUserId?: string | null,
): StoredAccount[] {
  localStorage.setItem(STORED_ACCOUNTS_KEY, JSON.stringify(accounts));
  const active =
    activeUserId === null
      ? null
      : (accounts.find((a) => a.userId === activeUserId) ?? accounts[0] ?? null);
  if (active) localStorage.setItem("auth_token", active.token);
  else localStorage.removeItem("auth_token");
  return accounts;
}

/** Put a bare token in localStorage with no stored-account list (legacy state). */
export function seedAuthToken(token = "test-token"): string {
  localStorage.setItem("auth_token", token);
  return token;
}
