/**
 *
 * The token has two homes: `localStorage.auth_token` and the `postory_accounts`
 * list behind the account switcher. A mistake here logs a user into someone
 * else's account, so these assert on the header of the NEXT real request, not
 * on a setter being called.
 *
 * There used to be a third — a non-httpOnly `auth_token` cookie at `path=/` for
 * a Next middleware that was never written. `next.config.ts` proxies `/ingest/*`
 * to product analytics and Next forwards the Cookie header upstream, so it shipped a
 * 30-day bearer token to a third party on every analytics request. The cookie
 * assertions below are now inverted: they guard that it stays gone.
 */
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { clearAuthToken, getAuthToken, setAuthToken } from "@/services/api";
import { getMe, login, logout } from "@/services/auth";
import { listPosts } from "@/services/posts";
import {
  STORED_ACCOUNTS_KEY,
  listStoredAccounts,
  upsertStoredAccount,
  type StoredAccount,
} from "@/services/storedAccounts";

import { makeUser } from "@/test/factories/user";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { AT_DATE } from "@/test/support/time";

// These are multi-request integration cases and the whole FE suite runs its
// files in parallel; the 5 s default trips on a loaded machine long before any
// of them is genuinely slow. Raised per FILE (not in vitest.config.mts, which is
// shared) so a real hang still fails rather than hanging the run.
vi.setConfig({ testTimeout: 30_000 });

const COOKIE = "auth_token";

function readCookie(name: string): string | undefined {
  return document.cookie
    .split(";")
    .map((c) => c.trim().split("="))
    .find(([k]) => k === name)?.[1];
}

function account(overrides: Partial<StoredAccount>): StoredAccount {
  return {
    userId: "u-a",
    email: "a@test.postory",
    name: "A",
    avatarUrl: null,
    token: "token-a",
    addedAt: AT_DATE.getTime(),
    ...overrides,
  };
}

afterEach(() => {
  clearAuthToken();
  document.cookie = `${COOKIE}=; path=/; max-age=0`;
});

describe("Login, then an authenticated request", () => {
  it("carries the token the login returned on the very next request, and writes no cookie", async () => {
    const user = makeUser({ email: "a@test.postory" });
    server.use(
      http.post(api("/api/auth/login"), () =>
        HttpResponse.json({ access_token: "jwt-from-login", token_type: "bearer" }),
      ),
      http.get(api("/api/auth/me"), () => HttpResponse.json(user)),
    );
    // A STALE token is already stored — the realistic case, because the reason
    // the user is on /login is usually that their old token stopped working.
    // Without this the "no bearer on login" assertion below is vacuous.
    setAuthToken("expired-jwt");
    const requests = captureRequests();

    const token = await login("a@test.postory", "hunter2");
    const me = await getMe();

    expect(token.access_token).toBe("jwt-from-login");
    expect(me.email).toBe("a@test.postory");

    const [loginReq, meReq] = await requests.all();
    // OAuth2 password grant: form-encoded, `username` (not `email`), no bearer.
    expect(loginReq.headers["content-type"]).toContain("application/x-www-form-urlencoded");
    expect(loginReq.textBody).toBe("username=a%40test.postory&password=hunter2");
    // The dead token must not ride along: FastAPI's dependency would resolve it
    // first and 401 the login itself, locking the user out of their own account.
    expect(loginReq.headers.authorization).toBeUndefined();
    // And the NEW token, not the stale one, on the very next request.
    expect(meReq.headers.authorization).toBe("Bearer jwt-from-login");

    expect(getAuthToken()).toBe("jwt-from-login");
    // localStorage is the ONLY home. A cookie here would be forwarded to
    // Product analytics by the /ingest rewrite on the next pageview.
    expect(readCookie(COOKIE)).toBeUndefined();
  });
});

describe("Logout clears every home", () => {
  it("leaves no bearer on the next request and empties localStorage and the cookie", async () => {
    server.use(
      http.post(api("/api/auth/login"), () =>
        HttpResponse.json({ access_token: "jwt-from-login", token_type: "bearer" }),
      ),
      http.get(api("/api/auth/me"), () => HttpResponse.json(makeUser())),
    );
    const requests = captureRequests();

    await login("a@test.postory", "hunter2");
    logout();
    await getMe();

    const calls = await requests.all();
    expect(calls.at(-1)!.path).toBe("/api/auth/me");
    expect(calls.at(-1)!.headers.authorization).toBeUndefined();
    expect(getAuthToken()).toBeNull();
    expect(localStorage.getItem("auth_token")).toBeNull();
    expect(readCookie(COOKIE)).toBeFalsy();
  });
});

describe("Switching accounts is tenant isolation at the client edge", () => {
  it("sends B's token immediately and leaves A's stored entry untouched", async () => {
    const a = account({ userId: "u-a", token: "token-a" });
    const b = account({ userId: "u-b", email: "b@test.postory", name: "B", token: "token-b" });
    upsertStoredAccount(a);
    upsertStoredAccount(b);
    setAuthToken(a.token);
    const requests = captureRequests();

    // Work as A first, so the swap below is a real swap and not just "the last
    // setAuthToken wins" — a per-module cached header would pass that but leak
    // A's posts into B's session here.
    await listPosts("draft");

    setAuthToken(b.token); // the switch the header dropdown performs
    await listPosts("draft");

    const [asA, asB] = await requests.matching("/api/posts");
    expect(asA.headers.authorization).toBe("Bearer token-a");
    expect(asB.headers.authorization).toBe("Bearer token-b");
    // Switching accounts must not resurrect the cookie either — the switcher
    // calls the same setAuthToken, so this is where a regression would land.
    expect(readCookie(COOKIE)).toBeUndefined();

    // The other tenant's credentials must survive the switch verbatim — losing
    // them logs the user out of A; mutating them is worse.
    const stored = listStoredAccounts();
    expect(stored).toHaveLength(2);
    expect(stored.find((s) => s.userId === "u-a")).toEqual(a);
    expect(JSON.parse(localStorage.getItem(STORED_ACCOUNTS_KEY)!)).toEqual([a, b]);
  });
});
