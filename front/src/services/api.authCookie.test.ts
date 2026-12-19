/**
 * The auth token must live in localStorage ONLY — never in a cookie.
 *
 * next.config.ts rewrites /ingest/* to product analytics, and Next's proxy forwards every
 * inbound header including Cookie, so any cookie on path=/ ships the 30-day JWT
 * to a third party on every pageview, autocapture event and recorder asset
 * fetch. Nothing reads the cookie (no middleware.ts, backend is Bearer-header
 * only), so the only correct number of cookie writes on login is zero.
 *
 * `document.cookie` is captured through a setter spy rather than jsdom's cookie
 * jar — same reason as api.tokens.test.ts: jsdom silently drops some writes, and
 * a spy proves a write did not happen at all, which is the whole point here.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { clearAuthToken, setAuthToken } from "./api";

let cookieWrites: string[] = [];
let originalCookie: PropertyDescriptor | undefined;
let originalLocation: PropertyDescriptor | undefined;

/** Pretend the page is served over `protocol` (jsdom defaults to http:). */
function setProtocol(protocol: "http:" | "https:") {
  originalLocation ??= Object.getOwnPropertyDescriptor(window, "location");
  const stub = { ...window.location, protocol, href: `${protocol}//localhost/` };
  Object.defineProperty(window, "location", { configurable: true, value: stub });
}

function spyOnCookie() {
  originalCookie ??= Object.getOwnPropertyDescriptor(Document.prototype, "cookie");
  Object.defineProperty(document, "cookie", {
    configurable: true,
    get: () => cookieWrites.join("; "),
    set: (value: string) => {
      cookieWrites.push(value);
    },
  });
}

beforeEach(() => {
  cookieWrites = [];
  spyOnCookie();
});

afterEach(() => {
  Reflect.deleteProperty(document, "cookie");
  if (originalCookie) Object.defineProperty(Document.prototype, "cookie", originalCookie);
  if (originalLocation) {
    Object.defineProperty(window, "location", originalLocation);
    originalLocation = undefined;
  }
  localStorage.clear();
});

describe("setAuthToken", () => {
  it("writes localStorage and NOT a cookie — a cookie would leak the JWT to the product analytics proxy", () => {
    setProtocol("https:");

    setAuthToken("t0k3n");

    expect(localStorage.getItem("auth_token")).toBe("t0k3n");
    expect(cookieWrites).toEqual([]);
  });

  it("writes no cookie on http either, so local dev matches prod", () => {
    setProtocol("http:");

    setAuthToken("t0k3n");

    expect(cookieWrites).toEqual([]);
  });
});

describe("clearAuthToken", () => {
  it("still expires the legacy cookie — users mid-session carry one from the old build", () => {
    setProtocol("http:");
    setAuthToken("t0k3n");
    cookieWrites = [];

    clearAuthToken();

    expect(localStorage.getItem("auth_token")).toBeNull();
    expect(cookieWrites[0]).toContain("auth_token=;");
    expect(cookieWrites[0]).toContain("path=/");
    expect(cookieWrites[0]).toContain("max-age=0");
  });
});

describe("module-scope purge", () => {
  it("expires a pre-existing auth_token cookie on import, before any request can carry it", async () => {
    // Module scope, not a React effect: an effect could lose the race with a
    // marketing-page pageview, which is exactly the request that leaks.
    vi.resetModules();
    cookieWrites = [];

    await import("./api");

    expect(cookieWrites).toHaveLength(1);
    expect(cookieWrites[0]).toContain("auth_token=;");
    expect(cookieWrites[0]).toContain("path=/");
    expect(cookieWrites[0]).toContain("max-age=0");
  });
});
