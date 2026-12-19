/**
 * The two global escape hatches (`limitHandler`, `xReauthHandler`) and the
 * Product analytics network-failure reporter.
 *
 * Both hatches are single-subscriber pub/subs fired from inside `apiRequest`,
 * so they are the only wiring between "any request anywhere hit a plan cap" and
 * the upgrade dialog. A regression is silent: the user gets a raw
 * `POST /api/... → 429: {…}` dump instead of a dialog, or an upgrade dialog for
 * a suspended account.
 */
import { http, HttpResponse } from "msw";
import analytics from "@/lib/analytics";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  ApiError,
  apiRequest,
  isLimitError,
  isLimitErrorDetail,
  isSocialAccountConflictError,
  isXReauthError,
  notifyLimitError,
  notifyXReauth,
  setLimitErrorHandler,
  setSocialAccountConflictHandler,
  setXReauthHandler,
  type LimitErrorCode,
} from "./api";
import { CREDITS_SPENT_EVENT } from "@/services/usage";

import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { describeCrossStack, readContract } from "@/test/support/backend";
import { advance, freezeAt } from "@/test/support/time";

// The suite shares one container with the other FE suites, so a worker can be
// starved for seconds at a time. Nothing here touches a real network (MSW runs
// in-process), so a generous ceiling costs nothing and removes the only source
// of flakiness observed in this directory.
vi.setConfig({ testTimeout: 20_000 });

const ENDPOINT = "/api/foo";
const ph = analytics as unknown as {
  __loaded: boolean;
  captureException: ReturnType<typeof vi.fn>;
  capture: ReturnType<typeof vi.fn>;
};

/** Fail one request at the network level and return the rejection. */
async function networkFail(endpoint: string, method: "GET" | "POST" = "POST") {
  server.use(
    http[method === "GET" ? "get" : "post"](api(endpoint), () => HttpResponse.error()),
  );
  if (method === "GET") {
    // GETs are replayed twice on a network error; drive both sleeps (700 ms +
    // 2 s) instead of waiting them out.
    const clock = freezeAt();
    const settled = apiRequest(endpoint, { method }).catch((e: unknown) => e);
    await advance(700 + 2000);
    const err = await settled;
    clock.restore();
    return err;
  }
  return apiRequest(endpoint, { method }).catch((e: unknown) => e);
}

/** Respond with `status` + `body` and return the thrown ApiError. */
async function fail(
  status: number,
  body: Record<string, unknown>,
  opts?: { suppressLimitHandler?: boolean },
) {
  server.use(http.post(api(ENDPOINT), () => HttpResponse.json(body, { status })));
  return apiRequest(ENDPOINT, { method: "POST", ...opts }).catch((e: unknown) => e as ApiError);
}

afterEach(() => {
  setLimitErrorHandler(null);
  setXReauthHandler(null);
  setSocialAccountConflictHandler(null);
  ph.__loaded = false;
});

describe("reportFetchNetworkFailure", () => {
  beforeEach(() => {
    ph.__loaded = true;
  });

  it("stays silent for a polling endpoint — a backgrounded tab is not an outage", async () => {
    await networkFail("/api/v1/notifications/unread-count", "GET");

    expect(ph.captureException).not.toHaveBeenCalled();
  });

  it.each([
    "/api/v1/calendar/timer/active",
    "/api/v1/notifications/unread-count",
    "/api/sessions/active-task",
    "/api/publish-tasks/status",
    "/api/publish-tasks/failures",
    "/api/telegram/status",
  ])("stays silent for the polling endpoint %s", async (endpoint) => {
    await networkFail(endpoint, "GET");

    expect(ph.captureException).not.toHaveBeenCalled();
  });

  it("still reports a near-miss of the failures read (/dismiss is user-driven)", async () => {
    // Anchored with `$` for exactly this reason: dismissing is a button press,
    // and its failure is something the user is waiting on.
    await networkFail("/api/publish-tasks/failures/dismiss", "POST");

    expect(ph.captureException).toHaveBeenCalledTimes(1);
  });

  it("stays silent for the fire-and-forget blog view beacon", async () => {
    await networkFail("/api/blog/posts/best-ai-instagram-post-generators/view", "POST");

    expect(ph.captureException).not.toHaveBeenCalled();
  });

  it("still reports a near-miss of the view beacon (a real blog read)", async () => {
    await networkFail("/api/blog/posts/best-ai-instagram-post-generators", "GET");

    expect(ph.captureException).toHaveBeenCalledTimes(1);
  });

  it("still reports a near-miss of a polling pattern (/runs/:id/cancel is user-driven)", async () => {
    // The polling pattern is anchored with `$`, so a sub-path is a real
    // user action and must not inherit the poll's silence.
    await networkFail("/api/publish-tasks/failures/dismiss", "POST");

    expect(ph.captureException).toHaveBeenCalledTimes(1);
  });

  it("reports a user-driven request once, tagged so the dashboard can group it", async () => {
    await networkFail("/api/posts", "POST");

    expect(ph.captureException).toHaveBeenCalledTimes(1);
    const [err, props] = ph.captureException.mock.calls[0] as [Error, Record<string, unknown>];
    expect(err).toBeInstanceOf(TypeError);
    expect(props).toMatchObject({
      error_origin: "fetch_network",
      endpoint: "/api/posts",
      method: "POST",
      source: "frontend",
    });
  });

  it("stays silent for an offline device — the request never left the phone", async () => {
    const original = Object.getOwnPropertyDescriptor(Navigator.prototype, "onLine");
    Object.defineProperty(window.navigator, "onLine", { configurable: true, get: () => false });

    const err = await networkFail("/api/posts", "POST");

    expect(ph.captureException).not.toHaveBeenCalled();
    // Still rejects: the caller must clear its spinner and show its own error.
    expect(err).toBeInstanceOf(TypeError);
    Reflect.deleteProperty(window.navigator, "onLine");
    if (original) Object.defineProperty(Navigator.prototype, "onLine", original);
  });

  it("stays silent for a drop that recovered before the report fired", async () => {
    // The iOS radio-handoff shape: the device goes offline mid-request, the
    // fetch dies, and connectivity is back by the time the reporter reads
    // `navigator.onLine` — so the check has to cover the request's whole span,
    // not just the instant the report runs. `onLine` stays true throughout.
    server.use(
      http.post(api("/api/posts"), () => {
        window.dispatchEvent(new Event("offline"));
        return HttpResponse.error();
      }),
    );

    const err = await apiRequest("/api/posts", { method: "POST" }).catch((e: unknown) => e);

    expect(ph.captureException).not.toHaveBeenCalled();
    // Still rejects: the caller must clear its spinner and show its own error.
    expect(err).toBeInstanceOf(TypeError);
  });

  it("still reports a failure when the drop ended BEFORE the request started", async () => {
    // The span starts at the fetch, so an earlier blip must not buy silence for
    // a genuine failure that happened once the device was back.
    window.dispatchEvent(new Event("offline"));

    await networkFail("/api/posts", "POST");

    expect(ph.captureException).toHaveBeenCalledTimes(1);
  });

  it("still reports a gateway 5xx that arrived while navigator claimed offline", async () => {
    // `onLine` can flip after the response lands. A 502 is a real answer from
    // nginx, so it is an outage signal no matter what the flag says.
    const original = Object.getOwnPropertyDescriptor(Navigator.prototype, "onLine");
    Object.defineProperty(window.navigator, "onLine", { configurable: true, get: () => false });
    server.use(http.post(api("/api/posts"), () => new HttpResponse(null, { status: 502 })));

    await apiRequest("/api/posts", { method: "POST" }).catch(() => {});

    expect(ph.captureException).toHaveBeenCalledTimes(1);
    const [, props] = ph.captureException.mock.calls[0] as [Error, Record<string, unknown>];
    expect(props).toMatchObject({ error_origin: "gateway_5xx", failure_category: "user_offline" });
    Reflect.deleteProperty(window.navigator, "onLine");
    if (original) Object.defineProperty(Navigator.prototype, "onLine", original);
  });

  it("stays silent for a hidden tab — the browser killed the fetch, the backend is fine", async () => {
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => "hidden",
    });

    const err = await networkFail("/api/posts", "POST");

    expect(ph.captureException).not.toHaveBeenCalled();
    // Still rejects: the page is alive and the caller must clear its spinner.
    expect(err).toBeInstanceOf(TypeError);
    Reflect.deleteProperty(document, "visibilityState");
  });

  it("stays silent when the tab was hidden mid-request and visible again by the rejection", async () => {
    // The Android case: the phone is locked
    // partway through a long request, so `visibilityState` may well read
    // "visible" again by the time the killed fetch rejects.
    const visibility = { state: "visible" };
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => visibility.state,
    });
    server.use(
      http.post(api("/api/posts"), async () => {
        visibility.state = "hidden";
        document.dispatchEvent(new Event("visibilitychange"));
        visibility.state = "visible";
        return HttpResponse.error();
      }),
    );

    await apiRequest("/api/posts", { method: "POST" }).catch(() => {});

    expect(ph.captureException).not.toHaveBeenCalled();
    Reflect.deleteProperty(document, "visibilityState");
  });

  it("captures nothing when product analytics has not initialised (declined consent / early load)", async () => {
    ph.__loaded = false;

    const err = await networkFail("/api/posts", "POST");

    expect(ph.captureException).not.toHaveBeenCalled();
    expect(err).toBeInstanceOf(TypeError);
  });

  it("still propagates the original error when the reporter itself throws", async () => {
    ph.captureException.mockImplementationOnce(() => {
      throw new Error("analytics exploded");
    });

    const err = await networkFail("/api/posts", "POST");

    expect(err).toBeInstanceOf(TypeError);
    expect((err as Error).message).not.toBe("analytics exploded");
  });
});

describe("isLimitErrorDetail", () => {
  describeCrossStack("against back/contracts/limit_error_codes.json", () => {
    it("recognises exactly the codes the backend raises", () => {
      const codes = readContract<string[]>("limit_error_codes");

      expect(codes.length).toBeGreaterThan(0);
      for (const code of codes) {
        expect(isLimitErrorDetail({ code })).toBe(true);
      }
    });
  });

  it.each([
    [{ code: "banned" }, "an unknown code"],
    [{ code: 123 }, "a non-string code"],
    ["suspended", "a plain string detail"],
    [null, "null"],
    [[], "an array"],
    [{ metric: "credits" }, "an object with no code at all"],
  ])("rejects %o (%s) so it can never open an upgrade dialog", (input, why) => {
    expect(isLimitErrorDetail(input), `${why} must never be treated as a limit`).toBe(false);
  });
});

describe("the global limit handler", () => {
  it("fires once with the structured detail on a 429, and still throws to the caller", async () => {
    const seen = vi.fn();
    setLimitErrorHandler(seen);

    const err = await fail(429, { detail: { code: "credit_limit", metric: "credits", limit: 50 } });

    expect(seen).toHaveBeenCalledTimes(1);
    expect(seen.mock.calls[0][0]).toMatchObject({ code: "credit_limit", limit: 50 });
    expect(err).toBeInstanceOf(ApiError);
    expect(isLimitError(err)).toBe(true);
  });

  it("fires on a full media library with its bytes, so the global dialog explains it", async () => {
    const seen = vi.fn();
    setLimitErrorHandler(seen);

    const err = await fail(429, {
      detail: { code: "media_library_full", metric: "library_bytes", current: 209_000_000, limit: 209_715_200 },
    });

    expect(seen).toHaveBeenCalledTimes(1);
    expect(seen.mock.calls[0][0]).toMatchObject({ code: "media_library_full", metric: "library_bytes", limit: 209_715_200 });
    expect(isLimitError(err)).toBe(true);
  });

  it("fires on a 403 feature_locked — the locked-feature dialog shares the mechanism", async () => {
    const seen = vi.fn();
    setLimitErrorHandler(seen);

    await fail(403, { detail: { code: "feature_locked", plan: "free" } });

    expect(seen).toHaveBeenCalledTimes(1);
  });

  it("does NOT fire for a banned/suspended 403 — that user needs support, not an upsell", async () => {
    const seen = vi.fn();
    setLimitErrorHandler(seen);

    const err = await fail(403, { detail: "Your account is suspended" });

    expect(seen).not.toHaveBeenCalled();
    expect(isLimitError(err)).toBe(false);
    expect((err as ApiError).detail).toBe("Your account is suspended");
  });

  it.each([400, 402, 500])(
    "does NOT fire on %i even with a known limit code — the status gate is part of the contract",
    async (status) => {
      const seen = vi.fn();
      setLimitErrorHandler(seen);

      await fail(status, { detail: { code: "credit_limit" } });

      expect(seen).not.toHaveBeenCalled();
    },
  );

  it("stays silent when the caller opted out, but still throws a recognisable limit error", async () => {
    // `sessions.sendMessage` renders its own inline notice; the guard must still
    // report `true` so the call site suppresses its raw toast.
    const seen = vi.fn();
    setLimitErrorHandler(seen);

    const err = await fail(429, { detail: { code: "credit_limit" } }, { suppressLimitHandler: true });

    expect(seen).not.toHaveBeenCalled();
    expect(isLimitError(err)).toBe(true);
  });

  it("swallows a throwing subscriber so one broken provider cannot break every request", () => {
    setLimitErrorHandler(() => {
      throw new Error("provider blew up");
    });
    setXReauthHandler(() => {
      throw new Error("provider blew up");
    });

    expect(() => notifyLimitError({ code: "credit_limit" as LimitErrorCode })).not.toThrow();
    expect(() => notifyXReauth()).not.toThrow();
  });
});

describe("a credit_limit refusal re-reads the shared balance", () => {
  let spent: number;
  const onSpent = () => {
    spent++;
  };
  beforeEach(() => {
    spent = 0;
    window.addEventListener(CREDITS_SPENT_EVENT, onSpent);
  });
  afterEach(() => {
    window.removeEventListener(CREDITS_SPENT_EVENT, onSpent);
  });

  it("fires credits-spent once on a 429 credit_limit, beside the dialog", async () => {
    const seen = vi.fn();
    setLimitErrorHandler(seen);

    const err = await fail(429, { detail: { code: "credit_limit", balance: 84.6, cost: 100 } });

    expect(spent).toBe(1);
    expect(seen).toHaveBeenCalledTimes(1);
    expect(isLimitError(err)).toBe(true);
  });

  it("fires even when the caller suppressed the dialog", async () => {
    await fail(429, { detail: { code: "credit_limit" } }, { suppressLimitHandler: true });

    expect(spent).toBe(1);
  });

  it.each([
    [429, "social_account_limit"],
    [429, "scheduled_posts_limit"],
    [403, "feature_locked"],
    [402, "credit_limit"],
  ])("stays silent on %i %s — no credit balance was refused", async (status, code) => {
    await fail(status, { detail: { code } });

    expect(spent).toBe(0);
  });
});

describe("the X re-auth handler", () => {
  it.each([
    [409, { code: "x_reauth_required" }, true],
    [409, { code: "already_subscribed" }, false],
    [401, { code: "x_reauth_required" }, false],
  ])(
    "on %i with %o the reconnect modal opens: %s",
    async (status, detail, shouldFire) => {
      const seen = vi.fn();
      setXReauthHandler(seen);

      const err = await fail(status, { detail });

      expect(seen).toHaveBeenCalledTimes(shouldFire ? 1 : 0);
      expect(isXReauthError(err)).toBe(shouldFire);
    },
  );
});

describe("the duplicate social-account handler", () => {
  it.each([
    [409, { code: "social_account_already_connected", platform: "x" }, true],
    [409, { code: "already_subscribed" }, false],
    [400, { code: "social_account_already_connected", platform: "x" }, false],
  ])(
    "on %i with %o the ownership modal opens: %s",
    async (status, detail, shouldFire) => {
      const seen = vi.fn();
      setSocialAccountConflictHandler(seen);

      const err = await fail(status, { detail });

      expect(seen).toHaveBeenCalledTimes(shouldFire ? 1 : 0);
      expect(isSocialAccountConflictError(err)).toBe(shouldFire);
    },
  );
});
