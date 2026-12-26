/**
 * The auth token's two homes (localStorage, in-flight header) and the
 * `apiFormRequest` login path.
 *
 * The token used to be mirrored into a non-httpOnly `auth_token` cookie at
 * `path=/`, for a Next middleware that was never written. `next.config.ts`
 * rewrites `/ingest/*` to product analytics, and Next's proxy copies every inbound header
 * — Cookie included — to the upstream, so that cookie shipped a 30-day bearer
 * token to a third party on every pageview, autocapture event and recorder
 * asset fetch. There is no revocation path for that token, so a single captured
 * value is full account takeover. The cookie is gone; only the delete remains.
 *
 * `document.cookie` is captured through a setter spy rather than jsdom's cookie
 * jar because jsdom SILENTLY DROPS a `Secure` cookie on an http origin — an
 * assertion that "no Secure cookie was written" would then pass vacuously.
 */
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, apiFormRequest, clearAuthToken, getAuthToken, setAuthToken } from "./api";
import * as auth from "./auth";

import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";

// The suite shares one container with the other FE suites, so a worker can be
// starved for seconds at a time. Nothing here touches a real network (MSW runs
// in-process), so a generous ceiling costs nothing and removes the only source
// of flakiness observed in this directory.
vi.setConfig({ testTimeout: 20_000 });

let cookieWrites: string[] = [];
let originalCookie: PropertyDescriptor | undefined;
let originalLocation: PropertyDescriptor | undefined;

/** Pretend the page is served over `protocol` (jsdom defaults to http:). */
function setProtocol(protocol: "http:" | "https:") {
  originalLocation ??= Object.getOwnPropertyDescriptor(window, "location");
  const stub = { ...window.location, protocol, href: `${protocol}//localhost/` };
  Object.defineProperty(window, "location", { configurable: true, value: stub });
}

beforeEach(() => {
  cookieWrites = [];
  originalCookie = Object.getOwnPropertyDescriptor(Document.prototype, "cookie");
  Object.defineProperty(document, "cookie", {
    configurable: true,
    get: () => cookieWrites.join("; "),
    set: (value: string) => {
      cookieWrites.push(value);
    },
  });
});

afterEach(() => {
  Reflect.deleteProperty(document, "cookie");
  if (originalCookie) Object.defineProperty(Document.prototype, "cookie", originalCookie);
  if (originalLocation) {
    Object.defineProperty(window, "location", originalLocation);
    originalLocation = undefined;
  }
});

describe("setAuthToken", () => {
  it("writes localStorage and NEVER a cookie — the cookie leaked the token to product analytics", async () => {
    setProtocol("https:");

    setAuthToken("t0k3n");

    expect(localStorage.getItem("auth_token")).toBe("t0k3n");
    // Not "no cookie containing the token" but "no cookie at all": anything
    // written here rides along to /ingest/* on every analytics request.
    expect(cookieWrites).toHaveLength(0);
  });

  it("writes no cookie on http either — the leak is not protocol-dependent", () => {
    setProtocol("http:");

    setAuthToken("t0k3n");

    expect(localStorage.getItem("auth_token")).toBe("t0k3n");
    expect(cookieWrites).toHaveLength(0);
  });

  it("the transport still carries the token, so dropping the cookie logged nobody out", async () => {
    setProtocol("https:");
    setAuthToken("t0k3n");
    const requests = captureRequests();

    await auth.getMe();

    const [req] = await requests.matching("/api/auth/me");
    expect(req.headers.authorization).toBe("Bearer t0k3n");
  });
});

describe("clearAuthToken", () => {
  it("clears both homes — a token left in either one keeps the user half-logged-in", () => {
    setProtocol("http:");
    setAuthToken("t0k3n");
    cookieWrites = [];

    clearAuthToken();

    expect(localStorage.getItem("auth_token")).toBeNull();
    // The delete stays even though nothing writes the cookie any more: users who
    // logged in before the fix still have a 30-day one in their browser.
    expect(cookieWrites[0]).toContain("auth_token=;");
    expect(cookieWrites[0]).toContain("path=/");
    expect(cookieWrites[0]).toContain("max-age=0");
  });

  it("is what logout() delegates to", () => {
    setProtocol("http:");
    setAuthToken("t0k3n");

    auth.logout();

    expect(localStorage.getItem("auth_token")).toBeNull();
    expect(cookieWrites.at(-1)).toContain("max-age=0");
  });
});

describe("getAuthToken", () => {
  it("returns null instead of throwing when storage is unavailable", () => {
    const spy = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("The operation is insecure.", "SecurityError");
    });

    expect(getAuthToken()).toBeNull();
    spy.mockRestore();
  });
});

describe("auth.login", () => {
  it("posts x-www-form-urlencoded with OAuth2's `username` field and stores the token", async () => {
    const requests = captureRequests();

    await auth.login("user@test.postory", "s3cret");

    const [req] = await requests.matching("/api/auth/login");
    expect(req.headers["content-type"]).toBe("application/x-www-form-urlencoded");
    expect(req.textBody).toBe("username=user%40test.postory&password=s3cret");
    expect(localStorage.getItem("auth_token")).toBe("test-token");
  });

  it("leaves storage untouched on 401 — no half-written session", async () => {
    server.use(
      http.post(api("/api/auth/login"), () =>
        HttpResponse.json({ detail: "Incorrect email or password" }, { status: 401 }),
      ),
    );

    await expect(auth.login("user@test.postory", "wrong")).rejects.toBeInstanceOf(ApiError);

    expect(localStorage.getItem("auth_token")).toBeNull();
    expect(cookieWrites).toHaveLength(0);
  });
});

describe("auth.googleAuth", () => {
  it("stores the token and sends no bearer, even when a stale one is present", async () => {
    localStorage.setItem("auth_token", "stale");
    const requests = captureRequests();

    await auth.googleAuth({ credential: "google-id-token" } as never);

    const [req] = await requests.matching("/api/auth/google");
    expect(req.headers.authorization).toBeUndefined();
    expect(localStorage.getItem("auth_token")).toBe("test-token");
  });
});

describe("auth.verifyEmail", () => {
  it("auto-logs the user in by storing the returned token", async () => {
    const token = "eyJhbGciOi.abc123.sig";
    const requests = captureRequests();
    server.use(
      http.get(api(`/api/auth/verify-email/${token}`), () =>
        HttpResponse.json({ access_token: "verified-token", token_type: "bearer" }),
      ),
    );

    await auth.verifyEmail(token);

    const [req] = await requests.matching("/api/auth/verify-email");
    expect(req.path).toBe(`/api/auth/verify-email/${token}`);
    expect(req.headers.authorization).toBeUndefined();
    expect(localStorage.getItem("auth_token")).toBe("verified-token");
  });

  it("carries this browser's session: an account that works unconfirmed is confirmed only by its own", async () => {
    localStorage.setItem("auth_token", "owner-session");
    const token = "confirm.abc.sig";
    const requests = captureRequests();
    server.use(
      http.get(api(`/api/auth/verify-email/${token}`), () =>
        HttpResponse.json({ access_token: "owner-new", token_type: "bearer" }),
      ),
    );

    await auth.verifyEmail(token);

    const [req] = await requests.matching("/api/auth/verify-email");
    expect(req.headers.authorization).toBe("Bearer owner-session");
  });
});

describe("auth.deleteAccount", () => {
  it("DELETEs the account and deliberately leaves the token for the caller to clear", async () => {
    localStorage.setItem("auth_token", "still-mine");
    const requests = captureRequests();
    server.use(
      http.delete(api("/api/auth/account"), () => new HttpResponse(null, { status: 204 })),
    );

    // 204 resolves `null` at runtime despite the `Promise<void>` signature.
    await expect(auth.deleteAccount()).resolves.toBeNull();

    const [req] = await requests.matching("/api/auth/account");
    expect(req.method).toBe("DELETE");
    expect(localStorage.getItem("auth_token")).toBe("still-mine");
  });
});

describe("apiFormRequest asymmetry", () => {
  it("never retries a 502 — login is a write and must stay single-shot", async () => {
    let hits = 0;
    server.use(
      http.post(api("/api/auth/login"), () => {
        hits += 1;
        return HttpResponse.json({ detail: "upstream" }, { status: 502 });
      }),
    );

    await expect(apiFormRequest("/api/auth/login", { username: "a", password: "b" })).rejects.toMatchObject({
      status: 502,
    });

    expect(hits).toBe(1);
  });

  it("has no limit hook at all — a 429 here can never open the upgrade dialog", async () => {
    const { setLimitErrorHandler } = await import("./api");
    const seen = vi.fn();
    setLimitErrorHandler(seen);
    server.use(
      http.post(api("/api/auth/login"), () =>
        HttpResponse.json({ detail: { code: "credit_limit" } }, { status: 429 }),
      ),
    );

    await expect(
      apiFormRequest("/api/auth/login", { username: "a", password: "b" }),
    ).rejects.toBeInstanceOf(ApiError);

    expect(seen).not.toHaveBeenCalled();
    setLimitErrorHandler(null);
  });
});
