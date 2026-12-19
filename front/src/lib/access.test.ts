/**
 * `lib/access.ts` — the one place the frontend decides what a user may do.
 *
 * Mirror of `back/app/services/access.py`, with one deliberate asymmetry that is the
 * whole reason this file exists: **the backend is the only party allowed to say
 * "lapsed"**. The client prefers the server's `access_state` and, when it is absent
 * (an old response, a partial rollout, a cached payload), degrades to `"active"` —
 * never to read-only. A client that guessed lapsed from a missing field would put
 * paid-up users into read-only mode across a deploy; the worst a wrong "active" costs
 * is one request the server refuses and explains.
 *
 * Every surface — banners, badges, sidebar CTAs, per-feature gates — reads these
 * helpers rather than a raw `subscription_status`, so a regression here is a wrong
 * gate on every page at once.
 *
 * `lapsed` is view mode: no trial, no plan and no credits. The account looks
 * around and writes drafts; everything else asks for the plan.
 */
import { describe, expect, test } from "vitest";

import {
  accessState,
  isReadOnly,
  type AccessState,
  type AccessUserLike,
} from "@/lib/access";
import { makeUser } from "@/test/factories/user";

describe("accessState", () => {
  test("prefers the server's own verdict over anything the client could infer", () => {
    // The backend knows things the client cannot — comp expiry, the mode flag
    // itself — so a declared state always wins.
    for (const state of ["active", "trialing", "lapsed"] as AccessState[]) {
      expect(accessState({ access_state: state })).toBe(state);
    }
  });

  test("degrades to active, never to lapsed, when the field is missing", () => {
    // The load-bearing asymmetry. A partial rollout, a cached payload or an old
    // response must not put a paying customer into read-only mode; the worst a
    // wrong "active" costs is one request the server refuses and explains.
    expect(accessState(undefined)).toBe("active");
    expect(accessState(null)).toBe("active");
    expect(accessState({})).toBe("active");
  });

  test("ignores an unrecognised state rather than passing it through", () => {
    // A typo'd or newly-added server state would otherwise reach the UI as a
    // string that falls through every branch — most of which fail open anyway,
    // so the honest answer is the safe default rather than a surprise value.
    expect(accessState({ access_state: "grace" } as AccessUserLike)).toBe("active");
    expect(accessState({ access_state: "" } as AccessUserLike)).toBe("active");
  });

  test("reads the same shape off a user, a subscription or a usage response", () => {
    // All three carry the identical field, and every helper here is structural
    // so no caller has to know which object it is holding.
    expect(accessState(makeUser({ access_state: "lapsed" }))).toBe("lapsed");
    expect(accessState({ access_state: "lapsed", plan: "free" } as AccessUserLike)).toBe(
      "lapsed",
    );
  });
});

describe("isReadOnly", () => {
  test("is true for exactly one state", () => {
    expect(isReadOnly({ access_state: "lapsed" })).toBe(true);
    expect(isReadOnly({ access_state: "active" })).toBe(false);
    expect(isReadOnly({ access_state: "trialing" })).toBe(false);
  });

  test("is false for an account on no plan the server calls active", () => {
    // An account from before the plans keeps working on its credits: the plan's
    // name alone never says view mode, the server's state does.
    expect(isReadOnly(makeUser({ plan: "free", access_state: "active" }))).toBe(false);
    expect(isReadOnly(makeUser())).toBe(false);
  });
});
