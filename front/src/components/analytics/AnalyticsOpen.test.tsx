/** Opening /analytics refreshes nothing: only a press on Refresh now does, and only the shown channel. */
import { describe, expect, it, vi } from "vitest";

import { fireEvent, renderWithProviders as render, screen } from "@/test/render";
import type { AnalyticsOverview, AnalyticsPeriod } from "@/services/analytics";
import type { ConnectorResponse } from "@/types/connector";

const svc = vi.hoisted(() => ({
  listConnectors: vi.fn<() => Promise<{ connectors: ConnectorResponse[] }>>(),
  getAnalyticsOverview: vi.fn<(id: string, period: AnalyticsPeriod) => Promise<AnalyticsOverview>>(),
}));
vi.mock("@/services/connectors", async (original) => ({
  ...(await original<typeof import("@/services/connectors")>()),
  listConnectors: svc.listConnectors,
}));
vi.mock("@/services/analytics", async (original) => ({
  ...(await original<typeof import("@/services/analytics")>()),
  getAnalyticsOverview: svc.getAnalyticsOverview,
}));

const refreshApi = vi.hoisted(() => ({ refresh: vi.fn(), getRun: vi.fn() }));
vi.mock("@/services/accountData", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/services/accountData")>();
  return { ...real, defaultAccountDataApi: { ...real.defaultAccountDataApi, ...refreshApi } };
});

import { AnalyticsView } from "./AnalyticsView";
import { useAnalytics } from "./useAnalytics";

const X = "00000000-0000-4000-8000-00000000000a";
const THREADS = "00000000-0000-4000-8000-00000000000c";
const STALE = new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString();

/** Both channels' data over an hour old: the old page would have charged a refresh on open. */
const channel = (id: string, platform: string) =>
  ({
    id, platform, platform_user_id: id, platform_username: platform, connected_at: "2026-10-01T00:00:00Z",
    data_summary: { posts: 4, replies: 0, last_updated_at: null, active_run: null, refreshed_at: STALE },
  }) as unknown as ConnectorResponse;

function Page() {
  return <AnalyticsView state={useAnalytics()} />;
}

describe("Opening /analytics", () => {
  it("starts no refresh on open, even on data over an hour old", async () => {
    window.history.replaceState(null, "", "/analytics?platform=threads");
    svc.listConnectors.mockResolvedValue({ connectors: [channel(X, "x"), channel(THREADS, "threads")] });
    svc.getAnalyticsOverview.mockReturnValue(new Promise<AnalyticsOverview>(() => {}));

    render(<Page />);

    await screen.findByTestId("channel-refresh-button");
    expect(window.location.search).toBe(`?account=${THREADS}`);
    // Give any effect its chance to fire: none may.
    await new Promise((r) => setTimeout(r, 50));
    expect(refreshApi.refresh).not.toHaveBeenCalled();
  });

  it("refreshes the shown channel alone on a press of Refresh now", async () => {
    window.history.replaceState(null, "", "/analytics?platform=threads");
    svc.listConnectors.mockResolvedValue({ connectors: [channel(X, "x"), channel(THREADS, "threads")] });
    svc.getAnalyticsOverview.mockReturnValue(new Promise<AnalyticsOverview>(() => {}));
    refreshApi.refresh.mockResolvedValue({
      run_id: "r1", status: "completed", cached: false, joined: true, refreshed_at: STALE, next_free_at: null,
      credits_charged: 0, run: { id: "r1", kind: "refresh", status: "completed", credits_charged: 1 },
    });

    render(<Page />);
    fireEvent.click(await screen.findByTestId("channel-refresh-button"));

    await vi.waitFor(() => expect(refreshApi.refresh).toHaveBeenCalledTimes(1));
    expect(refreshApi.refresh.mock.calls[0][0]).toBe(THREADS);
    expect(refreshApi.refresh.mock.calls[0][1]).toMatchObject({ trigger: "analytics" });
  });
});
