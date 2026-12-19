/**
 * Add-account state across a full-page OAuth redirect.
 *
 * The in-page (Google popup) path keeps its snapshot on a React ref, which the
 * X redirect destroys — so this module is the only thing standing between
 * "Continue with X" from `/login?addAccount=1` and an account swap nobody can
 * undo. The rollback is the part worth pinning: get it wrong and a user who hits
 * the cap loses the session they were already signed into.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  consumeAddAccountSnapshot,
  rollbackAddAccount,
  stashAddAccountSnapshot,
} from "./addAccountRedirect";
import { makeStoredAccount, seedStoredAccounts } from "@/test/factories/user";
import { getAuthToken } from "@/services/api";
import {
  exceedsAccountCap,
  listStoredAccounts,
  MAX_ACCOUNTS,
} from "@/services/storedAccounts";

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
});

afterEach(() => {
  vi.useRealTimers();
  window.localStorage.clear();
  window.sessionStorage.clear();
});

describe("the redirect snapshot", () => {
  it("captures the session that is about to be replaced", () => {
    const existing = makeStoredAccount({ userId: "user-a" });
    seedStoredAccounts([existing]);

    stashAddAccountSnapshot();
    const snap = consumeAddAccountSnapshot();

    expect(snap?.previousToken).toBe(existing.token);
    expect(snap?.previousAccounts).toHaveLength(1);
  });

  it("is single-use, so a reload cannot re-apply a stale rollback", () => {
    seedStoredAccounts([makeStoredAccount()]);
    stashAddAccountSnapshot();

    expect(consumeAddAccountSnapshot()).not.toBeNull();
    expect(consumeAddAccountSnapshot()).toBeNull();
  });

  it("reads as absent when nothing was stashed — a normal sign-in", () => {
    expect(consumeAddAccountSnapshot()).toBeNull();
  });

  it("expires instead of restoring an old account session", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-08-02T12:00:00Z"));
    seedStoredAccounts([makeStoredAccount()]);
    stashAddAccountSnapshot();

    vi.setSystemTime(new Date("2026-08-02T12:16:00Z"));
    expect(consumeAddAccountSnapshot()).toBeNull();
    vi.useRealTimers();
  });

  it("rejects a snapshot timestamped in the future", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-08-02T12:00:00Z"));
    seedStoredAccounts([makeStoredAccount()]);
    stashAddAccountSnapshot();

    vi.setSystemTime(new Date("2026-08-02T11:59:00Z"));
    expect(consumeAddAccountSnapshot()).toBeNull();
    vi.useRealTimers();
  });
});

describe("rollback", () => {
  it("restores both the account list and the active session", () => {
    const original = makeStoredAccount({ userId: "user-a" });
    seedStoredAccounts([original]);
    stashAddAccountSnapshot();
    const snap = consumeAddAccountSnapshot()!;

    // The callback has since stored a second account and switched to it.
    seedStoredAccounts([original, makeStoredAccount({ userId: "user-b" })], "user-b");

    rollbackAddAccount(snap);

    expect(listStoredAccounts().map((a) => a.userId)).toEqual(["user-a"]);
    expect(getAuthToken()).toBe(original.token);
  });
});

describe("the cap rule shared with the in-page flow", () => {
  const full = Array.from({ length: MAX_ACCOUNTS }, (_, i) =>
    makeStoredAccount({ userId: `user-${i}` }),
  );

  it("refuses one account past the cap", () => {
    expect(exceedsAccountCap(full, makeStoredAccount({ userId: "new" }))).toBe(
      true,
    );
  });

  it("lets a stored account sign in again — that is a switch, not an addition", () => {
    expect(exceedsAccountCap(full, full[0])).toBe(false);
  });


  it("allows the first extra account", () => {
    expect(
      exceedsAccountCap([full[0]], makeStoredAccount({ userId: "new" })),
    ).toBe(false);
  });
});
