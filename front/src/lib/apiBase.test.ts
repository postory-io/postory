/**
 * The three bases differ only in what they do with a *relative*
 * `NEXT_PUBLIC_API_URL`, which is exactly the configuration dev runs in — so
 * that is what these pin. Getting it wrong doesn't fail loudly: it builds
 * `//api/…`, a protocol-relative URL to a host named `api`, and the request
 * dies as an opaque "Failed to fetch".
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { getApiBase, getPublicApiBase, getServerApiBase } from "./apiBase";

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("getApiBase — what apiRequest prefixes onto an endpoint", () => {
  it("collapses same-origin '/' to nothing, so endpoints stay single-slashed", () => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "/");
    expect(getApiBase()).toBe("");
    expect(`${getApiBase()}/api/experiments/goal`).toBe("/api/experiments/goal");
  });

  it("strips a trailing slash off an absolute origin for the same reason", () => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "https://postory.io/");
    expect(getApiBase()).toBe("https://postory.io");
  });

  it("falls back to the local backend when nothing is configured", () => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", undefined as unknown as string);
    expect(getApiBase()).toBe("http://localhost:5551");
  });
});

describe("getPublicApiBase — URLs a crawler resolves, not us", () => {
  it("refuses a same-origin base: an og:image has no page to resolve against", () => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "/");
    expect(getPublicApiBase()).toBe("http://localhost:5551");
  });

  it("uses the public origin when there is one", () => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "https://postory.io");
    expect(getPublicApiBase()).toBe("https://postory.io");
  });

  it("ignores API_URL — the container address is unreachable from outside", () => {
    vi.stubEnv("API_URL", "http://back:5551");
    vi.stubEnv("NEXT_PUBLIC_API_URL", "https://postory.io");
    expect(getPublicApiBase()).toBe("https://postory.io");
  });
});

describe("getServerApiBase — fetches made by the server itself", () => {
  it("prefers the container network address", () => {
    vi.stubEnv("API_URL", "http://back:5551");
    vi.stubEnv("NEXT_PUBLIC_API_URL", "/");
    expect(getServerApiBase()).toBe("http://back:5551");
  });

  it("still yields an absolute URL when only a same-origin base is set", () => {
    vi.stubEnv("API_URL", undefined as unknown as string);
    vi.stubEnv("NEXT_PUBLIC_API_URL", "/");
    expect(getServerApiBase()).toBe("http://localhost:5551");
  });

  // A compose stack sets API_URL=http://back:5551 so it takes the
  // branch above; this is the fallback for any environment that leaves it unset.
  it("falls back to the public origin when API_URL is unset", () => {
    vi.stubEnv("API_URL", undefined as unknown as string);
    vi.stubEnv("NEXT_PUBLIC_API_URL", "https://postory.io");
    expect(getServerApiBase()).toBe("https://postory.io");
  });
});
