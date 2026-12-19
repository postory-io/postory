/**
 *
 * "Integration" here means the REAL `apiRequest`, the REAL service module, the
 * REAL global pub/sub and the REAL provider that subscribes to it, driven by MSW
 * responses copied from the FastAPI schemas. Nothing is mocked at a module seam.
 *
 * Three harness facts, so nobody rediscovers them:
 *  1. `apiRetry.ts` (imported by `api.ts`) installs its `pagehide`/`beforeunload`/
 *     `pageshow` listeners at MODULE scope, and `isNavigatingAway` is a module
 *     global there. A test that needs a fresh flag must `vi.resetModules()` +
 *     `await import("./api")`, or
 *     it poisons every later test in the file.
 *  2. The retry sleeps 700 ms. Without fake timers every retry case costs 700 ms
 *     of wall clock — `freezeAt()` + `await advance(700)`.
 *  3. the analytics library is mocked globally with `__loaded: false`; a test asserting a
 *     capture — or the ABSENCE of one — must flip `__loaded = true` first, or it
 *     passes for the wrong reason.
 */
import { http, HttpResponse } from "msw";
import analytics from "@/lib/analytics";
import { createElement } from "react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi, type Mock } from "vitest";

import { ApiError, apiRequest, isLimitError, isXReauthError, setLimitErrorHandler } from "@/services/api";
import { createPost } from "@/services/posts";
import { createPublishTask } from "@/services/publish-tasks";
import { createScheduledPosts } from "@/services/scheduled-posts";
import { sendMessage } from "@/services/sessions";
import { getUsage } from "@/services/usage";
import { BillingLimitProvider } from "@/components/billing/BillingLimitProvider";
import { XReauthProvider } from "@/components/connectors/XReauthProvider";

import { limitDetail, usageFixture } from "@/test/factories/billing";
import { limitError, nginxBadGateway, plainDetailError, xReauthError } from "@/test/factories/errors";
import { api } from "@/test/msw/base";
import { captureRequests, sequence } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { renderWithAuth } from "@/test/render/auth";
import { act, renderWithProviders, screen, waitFor } from "@/test/render";
import { advance, freezeAt } from "@/test/support/time";

// These are multi-request integration cases and the whole FE suite runs its
// files in parallel; the 5 s default trips on a loaded machine long before any
// of them is genuinely slow. Raised per FILE (not in vitest.config.mts, which is
// shared) so a real hang still fails rather than hanging the run.
vi.setConfig({ testTimeout: 30_000 });

interface AnalyticsDouble {
  __loaded: boolean;
  captureException: Mock;
  capture: Mock;
}
const ph = analytics as unknown as AnalyticsDouble;

afterEach(() => {
  setLimitErrorHandler(null);
  ph.__loaded = false;
});

describe("Quota wall, end to end", () => {
  const detail = limitDetail({
    code: "scheduled_posts_limit",
    metric: "scheduled_posts",
    current: 10,
    limit: 10,
    upgrade_message: "You have used all 10 scheduled posts on Free.",
  });
  const entries = [{ socialConnectionId: "c1", scheduledAt: "2026-07-20T09:00:00Z" }];

  // The provider's dialog is lazy (lazyRootDialogs): its
  // first render transforms the whole rootDialogs chunk, ~1 s on its own and
  // more on a loaded full-suite run — past waitFor's 1 s default. Warm it here
  // so the waitFor below measures the pub/sub, not the module transform.
  beforeAll(async () => {
    await import("@/components/providers/rootDialogs");
  }, 30_000);

  beforeEach(() => {
    server.use(
      http.post(api("/api/v1/scheduled-posts/"), () => HttpResponse.json({ detail }, { status: 429 })),
    );
  });


  it("hands the handler the whole detail once, and still throws so the call site can suppress its own toast", async () => {
    const seen: unknown[] = [];
    setLimitErrorHandler((d) => seen.push(d));

    const err = await createScheduledPosts("post-1", entries).catch((e) => e);

    expect(seen).toEqual([detail]);
    expect(isLimitError(err)).toBe(true);
    expect((err as ApiError).status).toBe(429);
  });
});

describe("Suppression contract", () => {
  it("keeps the global dialog shut for the chat, which renders its own inline notice", async () => {
    const seen: unknown[] = [];
    setLimitErrorHandler((d) => seen.push(d));
    server.use(http.post(api("/api/sessions/:id/messages"), () => limitError("credit_limit")));

    const err = await sendMessage("s1", { message: "hi" }).catch((e) => e);

    expect(seen).toEqual([]); // suppressLimitHandler: true
    // Still CLASSIFIED as a limit error, so the chat can render the upgrade CTA
    // and stay quiet about the raw 429.
    expect(isLimitError(err)).toBe(true);
  });
});

describe("A banned account is not a plan limit", () => {
  it("never opens the upgrade dialog for a plain-string 403, and keeps the human message intact", async () => {
    const seen: unknown[] = [];
    setLimitErrorHandler((d) => seen.push(d));
    server.use(http.post(api("/api/posts"), () => plainDetailError("Your account is suspended", 403)));

    const err = await createPost("hello").catch((e) => e);

    expect(seen).toEqual([]);
    expect(isLimitError(err)).toBe(false);
    expect((err as ApiError).status).toBe(403);
    expect((err as ApiError).detail).toBe("Your account is suspended");
    expect((err as ApiError).detailData).toBeNull();
  });
});

describe("X reauth, end to end", () => {
  it("opens the reconnect modal and marks the error so every call site stays quiet", async () => {
    renderWithProviders(createElement(XReauthProvider, null, null));
    server.use(http.post(api("/api/publish-tasks/"), () => xReauthError()));
    const requests = captureRequests();

    let err: unknown;
    await act(async () => {
      err = await createPublishTask("p1", "c1", "hi", "x").catch((e) => e);
    });

    // `PublishTaskProvider.dispatchBatch` returns false on exactly this guard,
    // which is what stops its status poller from starting.
    expect(isXReauthError(err)).toBe(true);
    await waitFor(() => expect(screen.getByText("Reconnect your X channel")).toBeInTheDocument());
    expect(await requests.count("/api/publish-tasks/")).toBe(1);
  });
});


describe("A deploy-window 502 must never double-publish", () => {
  it("issues exactly one POST /api/publish-tasks/ and surfaces the 502", async () => {
    server.use(http.post(api("/api/publish-tasks/"), () => nginxBadGateway(502)));
    const requests = captureRequests();

    const clock = freezeAt();
    const err = await createPublishTask("p1", "c1", "hi", "x").catch((e) => e);
    await advance(5_000); // prove nothing is queued behind a timer
    clock.restore();

    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(502);
    expect(await requests.count("/api/publish-tasks/")).toBe(1);
  });
});

describe("An aborted request hangs, on purpose", () => {
  it("never settles and never reports, so an unmounted component cannot log a phantom outage", async () => {
    ph.__loaded = true;
    server.use(http.get(api("/api/v1/scheduled-posts"), () => new Promise<never>(() => {})));
    const rejections: unknown[] = [];
    const onUnhandled = (reason: unknown) => rejections.push(reason);
    process.on("unhandledRejection", onUnhandled);

    const controller = new AbortController();
    let settled = false;
    void apiRequest("/api/v1/scheduled-posts", { signal: controller.signal }).then(
      () => {
        settled = true;
      },
      () => {
        settled = true;
      },
    );
    await new Promise((r) => setTimeout(r, 10));
    controller.abort();
    await new Promise((r) => setTimeout(r, 50));
    process.off("unhandledRejection", onUnhandled);

    expect(settled).toBe(false);
    expect(rejections).toEqual([]);
    expect(ph.captureException).not.toHaveBeenCalled();
  });
});

describe("A full-page navigation is silence, not an outage", () => {
  it("hangs, retries nothing and reports nothing when the page is already leaving", async () => {
    // `isNavigatingAway` is a module global with no reset hatch — a fresh module
    // instance is the only way to set it without poisoning later tests.
    vi.resetModules();
    const freshApi = await import("@/services/api");
    const freshAnalytics = (await import("@/lib/analytics")).default as unknown as AnalyticsDouble;
    freshAnalytics.__loaded = true;
    server.use(http.get(api("/api/plans"), () => HttpResponse.error()));
    const requests = captureRequests();

    freshApi.markFullPageNavigation();
    // Same contract as I22: the caller is left pending rather than rejected, so
    // an unmounting page cannot console.error a phantom outage on its way out.
    let settled = false;
    void freshApi.apiRequest("/api/plans", { skipAuth: true }).then(
      () => {
        settled = true;
      },
      () => {
        settled = true;
      },
    );
    await new Promise((r) => setTimeout(r, 50));

    expect(settled).toBe(false);
    expect(await requests.count("/api/plans")).toBe(1);
    expect(freshAnalytics.captureException).not.toHaveBeenCalled();
  });
});
