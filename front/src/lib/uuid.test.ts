/**
 * The idempotency keys the import and voice-refresh dialogs mint.
 *
 * The endpoints declare `Optional[uuid.UUID]`, so a "random enough" string is a
 * 422, not a degraded key — and `crypto.randomUUID` is secure-context only, so
 * the fallback fires on plain http (the dev stack reached from a phone on the
 * LAN) and has to produce a real v4.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { uuidV4 } from "./uuid";

const V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

const ORIGINAL = {
  randomUUID: crypto.randomUUID,
  getRandomValues: crypto.getRandomValues,
};

/** `delete` on a global is not reliable in jsdom; overwrite and restore. */
function withoutCrypto(...names: Array<"randomUUID" | "getRandomValues">) {
  for (const name of names) {
    Object.defineProperty(crypto, name, { value: undefined, configurable: true });
  }
}

afterEach(() => {
  Object.defineProperty(crypto, "randomUUID", {
    value: ORIGINAL.randomUUID,
    configurable: true,
  });
  Object.defineProperty(crypto, "getRandomValues", {
    value: ORIGINAL.getRandomValues,
    configurable: true,
  });
  vi.restoreAllMocks();
});

describe("uuidV4", () => {
  it("uses the platform generator when there is one", () => {
    const spy = vi
      .spyOn(crypto, "randomUUID")
      .mockReturnValue("11111111-2222-4333-8444-555555555555");
    expect(uuidV4()).toBe("11111111-2222-4333-8444-555555555555");
    expect(spy).toHaveBeenCalled();
  });

  it("still mints a real v4 without crypto.randomUUID", () => {
    withoutCrypto("randomUUID");
    expect(uuidV4()).toMatch(V4);
  });

  it("still mints a real v4 with neither crypto function", () => {
    withoutCrypto("randomUUID", "getRandomValues");
    const first = uuidV4();
    expect(first).toMatch(V4);
    expect(uuidV4()).not.toBe(first);
  });
});
