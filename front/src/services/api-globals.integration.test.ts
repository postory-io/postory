/**
 * What the handlers fire on: api.errors.test.ts;
 * the retry and a page being left: api.retry.test.ts.
 *
 * "Integration" here means the REAL `apiRequest`, the REAL service module, the
 * REAL global pub/sub and the REAL provider that subscribes to it, driven by MSW
 * responses copied from the FastAPI schemas. Nothing is mocked at a module seam.
 *
 * Two harness facts, so nobody rediscovers them:
 *  1. The retry sleeps 700 ms. Without fake timers every retry case costs 700 ms
 *     of wall clock — `freezeAt()` + `await advance(700)`.
 *  2. the analytics library is mocked globally with `__loaded: false`; a test asserting a
 *     capture — or the ABSENCE of one — must flip `__loaded = true` first, or it
 *     passes for the wrong reason.
 */
import { http, HttpResponse } from "msw";
import analytics from "@/lib/analytics";
import { createElement } from "react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi, type Mock } from "vitest";

import { ApiError, apiRequest, isXReauthError, setLimitErrorHandler } from "@/services/api";
import { createPublishTask } from "@/services/publish-tasks";
import { createScheduledPosts } from "@/services/scheduled-posts";
import { getUsage } from "@/services/usage";
import { BillingLimitProvider } from "@/components/billing/BillingLimitProvider";
import { XReauthProvider } from "@/components/connectors/XReauthProvider";

import { limitDetail, usageFixture } from "@/test/factories/billing";
import { nginxBadGateway, xReauthError } from "@/test/factories/errors";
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
