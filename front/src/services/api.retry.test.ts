/**
 * `apiRequest`'s silent replay, and the two ways a request can stop existing.
 *
 * This is the most dangerous behaviour in the client: a replayed idempotent
 * request is invisible to the caller, and a replayed WRITE would double-post to
 * X/Threads or double-charge a wallet. Every case below is a "how many times did
 * the server actually see this?" assertion.
 *
 * Harness notes:
 *  - The sleeps are real (700 ms, then 2 s for a network error); these tests
 *    drive them with fake timers.
 *  - `isNavigatingAway` lives at module scope and is cleared by a `pageshow`
 *    event (or a press after a cancelled leave) — the afterEach below dispatches
 *    a `pageshow` so the flag can never
 *    leak into the next test.
 */
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, apiRequest, markFullPageNavigation } from "./api";
import { clearFullPageNavigation, isNavigatingAwayNow } from "./apiRetry";

import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { advance, freezeAt } from "@/test/support/time";
import { goHidden, goVisible, restoreVisibility } from "@/test/support/visibility";

// The suite shares one container with the other FE suites, so a worker can be
// starved for seconds at a time. Nothing here touches a real network (MSW runs
// in-process), so a generous ceiling costs nothing and removes the only source
// of flakiness observed in this directory.
vi.setConfig({ testTimeout: 20_000 });

const ENDPOINT = "/api/foo";

/**
 * Serve a scripted sequence of responses on one endpoint and count the hits.
 * `null` in the list means "network-level failure" (a bare TypeError, what the
 * browser produces when the connection never completes).
 */
function script(method: "get" | "post" | "put" | "patch" | "delete", ...steps: (Response | null)[]) {
  const state = { hits: 0 };
  server.use(
    http[method](api(ENDPOINT), () => {
      const step = steps[Math.min(state.hits, steps.length - 1)];
      state.hits += 1;
      return step === null ? HttpResponse.error() : step.clone();
    }),
  );
  return state;
}

const ok = () => HttpResponse.json({ ok: true });
const gateway = (status: number) => HttpResponse.json({ detail: "upstream" }, { status });

afterEach(() => {
  // Clears `isNavigatingAway` — the module-scope listener api.ts registered.
  window.dispatchEvent(new Event("pageshow"));
  restoreVisibility();
});

describe("network failure on an idempotent request", () => {
  it("retries a GET once and resolves, so a connection blip self-heals", async () => {
    const state = script("get", null, ok());
    const clock = freezeAt();

    const pending = apiRequest(ENDPOINT);
    await advance(700);

    await expect(pending).resolves.toEqual({ ok: true });
    expect(state.hits).toBe(2);
    clock.restore();
  });

  /**
   * The iOS shape from prod: both attempts 700 ms apart died instantly, neither
   * reached nginx, and a reload 3-4 s later worked. The 2 s second retry is what
   * lets a gap of a few seconds heal without the visitor reloading.
   */
  it("retries a GET a second time after a longer pause and resolves", async () => {
    const state = script("get", null, null, ok());
    const clock = freezeAt();

    const pending = apiRequest(ENDPOINT);
    await advance(700);
    expect(state.hits).toBe(2);
    await advance(2000);

    await expect(pending).resolves.toEqual({ ok: true });
    expect(state.hits).toBe(3);
    clock.restore();
  });

  it("gives up after two retries and rejects with the original TypeError", async () => {
    const state = script("get", null, null, null);
    const clock = freezeAt();

    const pending = apiRequest(ENDPOINT);
    const settled = pending.catch((e: unknown) => e);
    await advance(700 + 2000);

    expect(await settled).toBeInstanceOf(TypeError);
    expect(state.hits).toBe(3);
    clock.restore();
  });

  it("honours the retry opt-out for a metered GET", async () => {
    const state = script("get", null, ok());

    await expect(apiRequest(ENDPOINT, { retryIdempotent: false })).rejects.toBeInstanceOf(TypeError);

    expect(state.hits).toBe(1);
  });

  it("never replays a POST — a second attempt would publish the same post twice", async () => {
    const state = script("post", null);

    await expect(apiRequest(ENDPOINT, { method: "POST" })).rejects.toBeInstanceOf(TypeError);

    expect(state.hits).toBe(1);
  });

  it.each(["PUT", "PATCH", "DELETE"] as const)(
    "never replays a %s — every write is single-shot",
    async (method) => {
      const state = script(method.toLowerCase() as "put" | "patch" | "delete", null);

      await expect(apiRequest(ENDPOINT, { method })).rejects.toBeInstanceOf(TypeError);

      expect(state.hits).toBe(1);
    },
  );
});

describe("transient upstream 5xx", () => {
  it("retries a GET through a deploy-window 502 and resolves", async () => {
    const state = script("get", gateway(502), ok());
    const clock = freezeAt();

    const pending = apiRequest(ENDPOINT);
    await advance(700);

    await expect(pending).resolves.toEqual({ ok: true });
    expect(state.hits).toBe(2);
    clock.restore();
  });

  // 520-523: Cloudflare's own "no usable answer from the origin" (INFRA browser-18077137).
  it.each([503, 504, 520, 521, 522, 523])("retries a GET once on %i", async (status) => {
    const state = script("get", gateway(status), ok());
    const clock = freezeAt();

    const pending = apiRequest(ENDPOINT);
    await advance(700);

    await expect(pending).resolves.toEqual({ ok: true });
    expect(state.hits).toBe(2);
    clock.restore();
  });

  it.each([524, 525, 526])("does NOT retry a Cloudflare %i — not a blip", async (status) => {
    const state = script("get", gateway(status), ok());

    await expect(apiRequest(ENDPOINT)).rejects.toMatchObject({ status });

    expect(state.hits).toBe(1);
  });

  it("does NOT retry a 500 — it is a real application error the backend already captured", async () => {
    const state = script("get", gateway(500), ok());

    await expect(apiRequest(ENDPOINT)).rejects.toMatchObject({ status: 500 });

    expect(state.hits).toBe(1);
  });

  it("throws ApiError(502) after the single retry also fails", async () => {
    const state = script("get", gateway(502), gateway(502));
    const clock = freezeAt();

    const pending = apiRequest(ENDPOINT);
    const settled = pending.catch((e: unknown) => e as ApiError);
    await advance(700);

    const err = (await settled) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(502);
    expect(state.hits).toBe(2);
    clock.restore();
  });

  it("honours the retry opt-out for a metered GET on 503", async () => {
    const state = script("get", gateway(503), ok());

    await expect(apiRequest(ENDPOINT, { retryIdempotent: false })).rejects.toMatchObject({
      status: 503,
    });

    expect(state.hits).toBe(1);
  });

  it("never retries a POST on 502 — the write may already have landed", async () => {
    const state = script("post", gateway(502));

    await expect(apiRequest(ENDPOINT, { method: "POST" })).rejects.toMatchObject({ status: 502 });

    expect(state.hits).toBe(1);
  });

  /**
   * The one exception, and only where the call site swore the write is
   * replayable. nginx cannot fail an inflight POST over to the deploy standby
   * (`proxy_next_upstream` excludes non-idempotent methods), so without this a
   * `back` swap turns /api/auth/welcome-done into a dead end — exactly what
   * stranded a signup on /welcome.
   */
  it("retries an opted-in POST through a deploy-window 502", async () => {
    const state = script("post", gateway(502), ok());
    const clock = freezeAt();

    const pending = apiRequest(ENDPOINT, { method: "POST", retryOnNetworkError: true });
    await advance(700);

    await expect(pending).resolves.toEqual({ ok: true });
    expect(state.hits).toBe(2);
    clock.restore();
  });

  it("still gives up after one retry on an opted-in POST", async () => {
    const state = script("post", gateway(502), gateway(502));
    const clock = freezeAt();

    const pending = apiRequest(ENDPOINT, { method: "POST", retryOnNetworkError: true });
    const settled = pending.catch((e: unknown) => e);
    await advance(700);

    expect(await settled).toBeInstanceOf(ApiError);
    expect(state.hits).toBe(2);
    clock.restore();
  });
});

describe("navigating away", () => {
  /**
   * A navigation-cancelled fetch is the abort case below wearing a different
   * type: no AbortSignal is passed, so the browser rejects with a plain network
   * TypeError instead of an AbortError. Rejecting would run every call site's
   * `catch { console.error(...) }`, and `ErrorReporter` forwards console.error
   * to product analytics — so leaving a page mid-load used to file real issues there, and
   * failed the route sweep, which navigates mid-load on purpose.
   */
  it("hangs instead of rejecting once a full-page navigation started, so no caller's catch runs", async () => {
    const analytics = (await import("@/lib/analytics")).default as unknown as {
      __loaded: boolean;
      captureException: ReturnType<typeof vi.fn>;
    };
    analytics.__loaded = true;
    const state = script("get", null, ok());
    const clock = freezeAt();

    markFullPageNavigation();
    const pending = apiRequest(ENDPOINT);
    let settled = false;
    void pending.then(
      () => {
        settled = true;
      },
      () => {
        settled = true;
      },
    );
    await advance(10_000);

    expect(settled).toBe(false);
    // Still exactly one hit: the retry is as pointless as the rejection.
    expect(state.hits).toBe(1);
    expect(analytics.captureException).not.toHaveBeenCalled();
    analytics.__loaded = false;
    clock.restore();
  });

  /**
   * The composer asks before a reload loses unsaved work; a
   * user who picks Stay keeps the page with no `pageshow`, and its real network
   * failures must reach product analytics again. The asking handler is added after
   * apiRetry's own, as in the app, so its verdict is read late.
   */
  it.each([
    { leave: "a leave the user cancelled", cancelled: true, cleared: true },
    { leave: "a leave nobody cancelled", cancelled: false, cleared: false },
  ])("$leave: the user's next press clears the flag — $cleared", ({ cancelled, cleared }) => {
    const ask = (event: Event) => event.preventDefault();
    if (cancelled) window.addEventListener("beforeunload", ask);
    window.dispatchEvent(new Event("beforeunload", { cancelable: true }));
    window.removeEventListener("beforeunload", ask);
    expect(isNavigatingAwayNow()).toBe(true);

    window.dispatchEvent(new Event("pointerdown"));
    expect(isNavigatingAwayNow()).toBe(!cleared);
  });

  // Android hands the authorize link to the provider's app: the page never leaves.
  it("coming back to a page that never left clears the flag", () => {
    markFullPageNavigation();
    goHidden();
    expect(isNavigatingAwayNow()).toBe(true);

    goVisible();
    expect(isNavigatingAwayNow()).toBe(false);
  });

  it("after a pagehide only the restore clears it", () => {
    markFullPageNavigation();
    window.dispatchEvent(new Event("pagehide"));
    goHidden();
    goVisible();
    clearFullPageNavigation();
    expect(isNavigatingAwayNow()).toBe(true);

    window.dispatchEvent(new Event("pageshow"));
    expect(isNavigatingAwayNow()).toBe(false);
  });
});

describe("abort", () => {
  /** Resolves true when `promise` is still pending after `ms` of fake time. */
  async function stillPending(promise: Promise<unknown>, ms: number): Promise<boolean> {
    let settled = false;
    void promise.then(
      () => {
        settled = true;
      },
      () => {
        settled = true;
      },
    );
    await advance(ms);
    return !settled;
  }

  it("hangs forever on an aborted fetch instead of rejecting — callers' catch blocks must not run", async () => {
    // Deliberate: an unmounted component's `catch` would otherwise toast an
    // error the user caused by navigating. `calendar.getHistory` wraps these in
    // Promise.allSettled and would hang there too, which is the accepted cost.
    server.use(http.get(api(ENDPOINT), () => ok()));
    const clock = freezeAt();
    const controller = new AbortController();
    controller.abort();

    const pending = apiRequest(ENDPOINT, { signal: controller.signal });

    expect(await stillPending(pending, 10_000)).toBe(true);
    clock.restore();
  });

  it("hangs the same way when the abort lands while the body is being parsed", async () => {
    server.use(http.get(api(ENDPOINT), () => ok()));
    const jsonSpy = vi
      .spyOn(Response.prototype, "json")
      .mockRejectedValueOnce(new DOMException("aborted", "AbortError"));
    const clock = freezeAt();

    const pending = apiRequest(ENDPOINT);

    expect(await stillPending(pending, 10_000)).toBe(true);
    clock.restore();
    jsonSpy.mockRestore();
  });
});
