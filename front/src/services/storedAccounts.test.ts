/**
 * `storedAccounts.ts` — the multi-account switcher's localStorage list.
 *
 * This list holds BEARER TOKENS for every account signed in on this browser, so
 * two properties matter beyond the obvious: a malformed entry must never reach a
 * caller (it would be handed to `setAuthToken` as `undefined`), and a hostile
 * storage environment must degrade rather than throw — the reads happen in
 * always-mounted providers, where a throw takes down the page.
 *
 * `MAX_ACCOUNTS` is a UX guardrail, NOT a security boundary; the tests below
 * assert the cap's behaviour without implying it is enforcement.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  clearStoredAccounts,
  findStoredAccountByToken,
  isAccountsFull,
  listStoredAccounts,
  removeStoredAccount,
  setStoredAccounts,
  STORED_ACCOUNTS_KEY,
  upsertStoredAccount,
  type StoredAccount,
} from "./storedAccounts";

// The suite shares one container with the other FE suites, so a worker can be
// starved for seconds at a time. Nothing here touches a real network, so a
// generous ceiling costs nothing and removes the only source of flakiness
// observed in this directory.
vi.setConfig({ testTimeout: 20_000 });

function account(overrides: Partial<StoredAccount> = {}): StoredAccount {
  return {
    userId: "u1",
    email: "a@test.postory",
    name: "A",
    avatarUrl: null,
    token: "tok-a",
    addedAt: 1_000,
    ...overrides,
  };
}

const seed = (value: unknown) =>
  localStorage.setItem(
    STORED_ACCOUNTS_KEY,
    typeof value === "string" ? value : JSON.stringify(value),
  );

/** localStorage that reads from `backing` but throws on every write. */
function writeProtectedStorage(backing: Record<string, string>) {
  const original = Object.getOwnPropertyDescriptor(window, "localStorage");
  const boom = () => {
    throw new DOMException("QuotaExceededError", "QuotaExceededError");
  };
  Object.defineProperty(window, "localStorage", {
    configurable: true,
    value: {
      getItem: (key: string) => backing[key] ?? null,
      setItem: boom,
      removeItem: boom,
      clear: () => {},
      key: () => null,
      length: 0,
    },
  });
  return () => {
    if (original) Object.defineProperty(window, "localStorage", original);
  };
}

let restoreStorage: (() => void) | null = null;
afterEach(() => {
  restoreStorage?.();
  restoreStorage = null;
});

describe("listStoredAccounts", () => {
  it.each([
    ["an absent key", null],
    ["a non-JSON string", "not json"],
    ["JSON that is not an array", '{"a":1}'],
  ])("returns [] for %s instead of throwing", (_label, raw) => {
    if (raw !== null) seed(raw);

    expect(listStoredAccounts()).toEqual([]);
  });

  it("drops an entry missing its token — a tokenless account cannot be switched to", () => {
    const valid = account();
    seed([valid, { userId: "u2", email: "b@test.postory", addedAt: 2_000 }]);

    expect(listStoredAccounts()).toEqual([valid]);
  });
});

describe("upsertStoredAccount", () => {
  it("appends an account the browser has not seen before", () => {
    seed([account()]);

    const list = upsertStoredAccount(account({ userId: "u2", token: "tok-b", addedAt: 2_000 }));

    expect(list.map((a) => a.userId)).toEqual(["u1", "u2"]);
    expect(listStoredAccounts()).toHaveLength(2);
  });

  it("refreshes an existing account's token but KEEPS its original addedAt", () => {
    // addedAt drives the switcher's ordering; re-stamping it on every token
    // refresh would reshuffle the menu under the user's cursor.
    seed([account({ addedAt: 1_000 })]);

    upsertStoredAccount(account({ token: "tok-new", name: "A2", addedAt: 9_999 }));

    const [stored] = listStoredAccounts();
    expect(stored.token).toBe("tok-new");
    expect(stored.name).toBe("A2");
    expect(stored.addedAt).toBe(1_000);
  });
});

describe("removeStoredAccount", () => {
  it("is a no-op for an id that is not stored", () => {
    seed([account()]);

    const list = removeStoredAccount("nobody");

    expect(list).toHaveLength(1);
    expect(listStoredAccounts()).toHaveLength(1);
  });
});

describe("findStoredAccountByToken", () => {
  it("never matches on an empty token, even when an entry has one", () => {
    // An empty active token must not resolve to a real account — that would
    // show another user's identity in the header.
    seed([account({ token: "" }), account({ userId: "u2", token: "tok-b" })]);

    expect(findStoredAccountByToken("")).toBeNull();
    expect(findStoredAccountByToken("tok-b")?.userId).toBe("u2");
  });
});

describe("isAccountsFull", () => {
  const accounts = (n: number) =>
    Array.from({ length: n }, (_, i) => account({ userId: `u${i}`, token: `tok-${i}` }));

  it("is full at ten regular accounts", () => {
    seed(accounts(10));

    expect(isAccountsFull()).toBe(true);
  });


  it.each([0, 9])("is not full with %i accounts", (n) => {
    seed(accounts(n));

    expect(isAccountsFull()).toBe(false);
  });
});

describe("setStoredAccounts", () => {
  it("replaces the list wholesale — the add-account rollback path", () => {
    seed([account(), account({ userId: "u2", token: "tok-b" })]);
    const snapshot = [account()];

    setStoredAccounts(snapshot);

    expect(listStoredAccounts()).toEqual(snapshot);
  });
});

describe("hostile storage", () => {
  it("swallows a quota error on every writer and keeps serving the last good read", () => {
    const backing = { [STORED_ACCOUNTS_KEY]: JSON.stringify([account()]) };
    restoreStorage = writeProtectedStorage(backing);

    expect(() => upsertStoredAccount(account({ userId: "u2", token: "tok-b" }))).not.toThrow();
    expect(() => removeStoredAccount("u1")).not.toThrow();
    expect(() => setStoredAccounts([])).not.toThrow();
    expect(() => clearStoredAccounts()).not.toThrow();
    expect(listStoredAccounts()).toEqual([account()]);
  });
});
