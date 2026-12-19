/**
 * The console.error interceptor forwards errors to product analytics — except a handled
 * plan/credit limit refusal, which `services/api.ts` already turned into the
 * limit dialog (e.g. "Failed to buy account slot:" with a 429 credit_limit
 * ApiError), so it is no `$exception`.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render } from "@testing-library/react";
import analytics from "@/lib/analytics";

import { ApiError } from "@/services/api";

import { ErrorReporter } from "./ErrorReporter";

const captureException = vi.mocked(analytics.captureException);

function setLoaded(loaded: boolean) {
  Object.assign(analytics, { __loaded: loaded });
}

describe("ErrorReporter console.error interceptor", () => {
  let unmount: () => void;
  let silenced: typeof console.error;

  beforeEach(() => {
    // Keep the test output clean: the interceptor wraps whatever console.error
    // is at mount, so stub it first.
    silenced = console.error;
    console.error = vi.fn();
    setLoaded(true);
    captureException.mockClear();
    ({ unmount } = render(<ErrorReporter />));
  });

  afterEach(() => {
    unmount();
    console.error = silenced;
    setLoaded(false);
  });

  it("does not report a structured limit refusal (429 credit_limit)", () => {
    const err = new ApiError(
      429,
      { code: "credit_limit", current: 100, limit: 84 },
      { method: "POST", endpoint: "/api/media/upload" },
    );
    console.error("Upload failed:", err);
    expect(captureException).not.toHaveBeenCalled();
  });

  it("still reports a 500 ApiError", () => {
    const err = new ApiError(500, "boom", { method: "POST", endpoint: "/api/media/upload" });
    console.error("Upload failed:", err);
    expect(captureException).toHaveBeenCalledTimes(1);
    expect(captureException.mock.calls[0][0]).toBe(err);
  });

  it("still reports a 429 that is not a limit code (rate limit)", () => {
    const err = new ApiError(429, "Rate limit exceeded", { method: "POST", endpoint: "/api/x" });
    console.error("Rate limited:", err);
    expect(captureException).toHaveBeenCalledTimes(1);
  });

  it("leaves a credentials 401 to AuthProvider's session re-check", () => {
    const err = new ApiError(401, "Could not validate credentials", { method: "GET", endpoint: "/api/home/setup" });
    console.error("Failed to read a start page band fact:", err);
    expect(captureException).not.toHaveBeenCalled();
  });

  it("still reports an email_not_verified 401", () => {
    const err = new ApiError(401, "Email not verified", {
      method: "GET",
      endpoint: "/api/usage/me",
      body: { detail: "Email not verified", code: "email_not_verified" },
    });
    console.error("Failed to load usage:", err);
    expect(captureException).toHaveBeenCalledTimes(1);
  });

  it("skips React's own warning but reports an error that only quotes the word", () => {
    vi.mocked(analytics.capture).mockClear();
    console.error("Warning: Each child in a list should have a unique \"key\" prop.");
    expect(vi.mocked(analytics.capture)).not.toHaveBeenCalledWith("$exception", expect.anything());

    const err = new Error("Plan checkout failed. Warning: card declined by ReactDOM-like issuer");
    console.error("Checkout:", err);
    expect(captureException).toHaveBeenCalledExactlyOnceWith(err, expect.anything());
  });

  it("still reports a plain Error", () => {
    const err = new Error("something broke in the reporter test");
    console.error("Oops:", err);
    expect(captureException).toHaveBeenCalledTimes(1);
    expect(captureException.mock.calls[0][0]).toBe(err);
  });
});
