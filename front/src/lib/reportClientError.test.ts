/**
 * `reportClientError` is the FE's error-quota gate. Every catch-then-toast site in
 * the app calls it, and `console.error` is intercepted by `components/ErrorReporter`
 * and forwarded to product analytics Error Tracking — so a wrong answer here is either a
 * flood of duplicate issues (money + noise) or a real client bug that vanishes
 * behind a toast forever.
 *
 * Three classes are deliberately dropped because something else already owns them:
 * ApiError (4xx is business logic, 5xx is captured by the backend), the API
 * client's fetch network failures (reported once by `services/api.ts`, which additionally filters the
 * benign navigate-away case) and AbortError (a cancelled request is not a failure).
 */
import { afterEach, describe, expect, test, vi } from "vitest";

import { ApiError, markApiNetworkFailure } from "@/services/api";

import { isFetchNetworkError, reportClientError } from "./reportClientError";
import { reportCalendarError } from "./reportCalendarError";

function apiNetworkFailure() {
  const err = new TypeError("Failed to fetch");
  markApiNetworkFailure(err);
  return err;
}

function spyOnConsoleError() {
  return vi.spyOn(console, "error").mockImplementation(() => {});
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("isFetchNetworkError", () => {
  // An error the API client's fetch rejected with is marked where it
  // happens; the browser's words never decide.
  test("an error the API client marked is a network failure", () => {
    expect(isFetchNetworkError(apiNetworkFailure())).toBe(true);
  });

  // P0. A genuine JS bug is ALSO a TypeError. Classing it as a network blip
  // would silence the single most common real client crash.
  test("a real TypeError bug is not a network failure", () => {
    expect(isFetchNetworkError(new TypeError("x is not a function"))).toBe(false);
  });

  // The browser's message alone is not the mark.
  test.each([
    ["an unmarked TypeError saying Failed to fetch", new TypeError("Failed to fetch")],
    ["a plain Error with the same message", new Error("Failed to fetch")],
    ["a bare string", "Failed to fetch"],
    ["null", null],
    ["undefined", undefined],
  ])("%s is not a network failure", (_label, value) => {
    expect(isFetchNetworkError(value)).toBe(false);
  });
});

describe("reportClientError", () => {
  // A 4xx is expected business logic; `services/api.ts` deliberately
  // reports neither 4xx nor 5xx from here.
  test("an ApiError is not logged", () => {
    const spy = spyOnConsoleError();
    reportClientError("load skills", new ApiError(404, "Not found"));
    expect(spy).not.toHaveBeenCalled();
  });

  // Already reported exactly once by `reportFetchNetworkFailure`.
  test("a fetch network TypeError is not logged", () => {
    const spy = spyOnConsoleError();
    reportClientError("load skills", apiNetworkFailure());
    expect(spy).not.toHaveBeenCalled();
  });

  // A cancelled in-flight request (component unmounted, user navigated).
  test("a DOMException AbortError is not logged", () => {
    const spy = spyOnConsoleError();
    reportClientError("load skills", new DOMException("aborted", "AbortError"));
    expect(spy).not.toHaveBeenCalled();
  });

  // The non-DOMException branch: some libraries throw a plain Error with
  // `name = "AbortError"`.
  test("a plain Error named AbortError is not logged", () => {
    const spy = spyOnConsoleError();
    reportClientError("load skills", Object.assign(new Error("x"), { name: "AbortError" }));
    expect(spy).not.toHaveBeenCalled();
  });

  // P0. What is left IS the real bug, and it must reach product analytics with BOTH
  // the context label (what broke) and the Error (the stack).
  test("a genuine error is logged once with its context and the error itself", () => {
    const spy = spyOnConsoleError();
    const err = new Error("boom");
    reportClientError("load skills", err);
    expect(spy).toHaveBeenCalledTimes(1);
    expect(spy).toHaveBeenCalledWith("load skills", err);
  });

  test("a non-Error throwable still reaches the reporter", () => {
    const spy = spyOnConsoleError();
    reportClientError("parse response", { code: 42 });
    expect(spy).toHaveBeenCalledWith("parse response", { code: 42 });
  });
});

describe("reportCalendarError", () => {
  // The prefix is what groups calendar issues in Analytics.
  test("prefixes the context so product analytics groups calendar issues", () => {
    const spy = spyOnConsoleError();
    const err = new Error("boom");
    reportCalendarError("move post", err);
    expect(spy).toHaveBeenCalledWith("[calendar] move post", err);
  });

  test("inherits the same filtering", () => {
    const spy = spyOnConsoleError();
    reportCalendarError("move post", new ApiError(422, "bad"));
    reportCalendarError("move post", apiNetworkFailure());
    expect(spy).not.toHaveBeenCalled();
  });
});
