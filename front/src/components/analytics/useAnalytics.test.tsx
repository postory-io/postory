/** useAnalytics never shows one account's numbers under another's name, keeps the pick in the URL, and opens on the channel the URL names (`?platform=` too). */
import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { AnalyticsOverview, AnalyticsPeriod } from "@/services/analytics";
import type { ConnectorResponse } from "@/types/connector";

const svc = vi.hoisted(() => ({
  listConnectors: vi.fn<() => Promise<{ connectors: ConnectorResponse[] }>>(),
  getAnalyticsOverview: vi.fn<(id: string, period: AnalyticsPeriod) => Promise<AnalyticsOverview>>(),
}));
vi.mock("@/services/connectors", () => ({ listConnectors: svc.listConnectors }));
vi.mock("@/services/analytics", async (original) => ({
  ...(await original<typeof import("@/services/analytics")>()),
  getAnalyticsOverview: svc.getAnalyticsOverview,
}));

import { defaultAnalyticsAccount, resolveAnalyticsAccount, useAnalytics } from "./useAnalytics";

const X = "00000000-0000-4000-8000-00000000000a";
const BSKY = "00000000-0000-4000-8000-00000000000b";

const account = (id: string, platform: string) => ({ id, platform }) as ConnectorResponse;
/** The hook reads only `connection_id`; the rest of the payload is the view's. */
const overview = (id: string, days: AnalyticsPeriod) => ({ connection_id: id, days: typeof days === "number" ? days : 1 }) as AnalyticsOverview;

function deferred<T>() {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

async function loadedOnX() {
  const hook = renderHook(() => useAnalytics());
  await waitFor(() => expect(hook.result.current.overview?.connection_id).toBe(X));
  return hook;
}

describe("useAnalytics", () => {
  beforeEach(() => {
    window.history.replaceState(null, "", "/analytics");
    vi.spyOn(console, "error").mockImplementation(() => {});
    svc.listConnectors.mockResolvedValue({ connectors: [account(X, "x"), account(BSKY, "bluesky")] });
    svc.getAnalyticsOverview.mockImplementation(async (id, days) => overview(id, days));
  });

  it("drops the previous account's overview while the switched-to one is still loading", async () => {
    const { result } = await loadedOnX();
    const slow = deferred<AnalyticsOverview>();
    svc.getAnalyticsOverview.mockReturnValueOnce(slow.promise);

    act(() => result.current.setConnectionId(BSKY));

    expect(result.current.overview).toBeNull();
    expect(result.current.loading).toBe(true);
    await act(async () => slow.resolve(overview(BSKY, 30)));
    expect(result.current.overview?.connection_id).toBe(BSKY);
  });

  it("shows the error, not the previous account's numbers, when the switched-to fetch fails", async () => {
    const { result } = await loadedOnX();
    svc.getAnalyticsOverview.mockRejectedValueOnce(new Error("502"));

    act(() => result.current.setConnectionId(BSKY));

    await waitFor(() => expect(result.current.error).toBe(true));
    expect(result.current.overview).toBeNull();
  });

  it("keeps the same account's overview, dimmed, while another period loads", async () => {
    const { result } = await loadedOnX();
    const slow = deferred<AnalyticsOverview>();
    svc.getAnalyticsOverview.mockReturnValueOnce(slow.promise);

    act(() => result.current.setPeriod(7));

    expect(result.current.loading).toBe(true);
    expect(result.current.overview).toEqual(overview(X, 30));
    await act(async () => slow.resolve(overview(X, 7)));
    expect(result.current.overview).toEqual(overview(X, 7));
  });

  it("opens on the account and period the URL names", async () => {
    window.history.replaceState(null, "", `/analytics?account=${BSKY}&days=90`);
    const { result } = renderHook(() => useAnalytics());

    await waitFor(() => expect(result.current.overview?.connection_id).toBe(BSKY));
    expect(result.current.connectionId).toBe(BSKY);
    expect(result.current.period).toBe(90);
    expect(svc.getAnalyticsOverview).toHaveBeenCalledWith(BSKY, 90);
    expect(svc.getAnalyticsOverview).not.toHaveBeenCalledWith(X, expect.anything());
  });

  it("opens on one day the URL names, and on 30 days for the 2 years the page no longer has", async () => {
    window.history.replaceState(null, "", "/analytics?days=yesterday");
    const { result, unmount } = await loadedOnX();
    expect(result.current.period).toBe("yesterday");
    expect(svc.getAnalyticsOverview).toHaveBeenCalledWith(X, "yesterday");
    unmount();

    window.history.replaceState(null, "", "/analytics?days=730");
    expect((await loadedOnX()).result.current.period).toBe(30);
  });

  it("falls back to the first account and 30 days when the URL names a gone account and an unknown period", async () => {
    window.history.replaceState(null, "", "/analytics?account=00000000-0000-4000-8000-0000000000ff&days=45");
    const { result } = await loadedOnX();

    expect(result.current.connectionId).toBe(X);
    expect(result.current.period).toBe(30);
  });

  it("opens on a channel with no reconnect state that holds data", async () => {
    const THREADS = "00000000-0000-4000-8000-00000000000c";
    const dead = { id: THREADS, platform: "threads", requires_reauth: true, data_summary: { posts: 40 } } as unknown as ConnectorResponse;
    const empty = { id: BSKY, platform: "bluesky", data_summary: { posts: 0 } } as unknown as ConnectorResponse;
    const held = { id: X, platform: "x", data_summary: { posts: 42 } } as unknown as ConnectorResponse;
    // An X channel the Channels page marks "Reconnect needed" (expired token) is passed over too (QA FIX).
    const expiredX = { id: "00000000-0000-4000-8000-00000000000d", platform: "x", token_status: "expired", data_summary: { posts: 20 } } as unknown as ConnectorResponse;
    expect(defaultAnalyticsAccount([dead, expiredX, empty, held])?.id).toBe(X);
    expect(defaultAnalyticsAccount([dead, empty, held])?.id).toBe(X);
    expect(defaultAnalyticsAccount([dead, empty])?.id).toBe(BSKY);
    expect(defaultAnalyticsAccount([dead])?.id).toBe(THREADS);
    expect(defaultAnalyticsAccount([])).toBeNull();

    svc.listConnectors.mockResolvedValue({ connectors: [dead, empty, held] });
    const { result } = renderHook(() => useAnalytics());
    await waitFor(() => expect(result.current.connectionId).toBe(X));
    // The user's pick in the URL still wins, a dead channel too.
    act(() => result.current.setConnectionId(THREADS));
    await waitFor(() => expect(result.current.connectionId).toBe(THREADS));
  });

  it("opens on the network `?platform=` names, never fetching another channel, and pins it as account=", async () => {
    window.history.replaceState(null, "", "/analytics?platform=bluesky");
    const { result } = renderHook(() => useAnalytics());

    await waitFor(() => expect(result.current.overview?.connection_id).toBe(BSKY));
    expect(result.current.connectionId).toBe(BSKY);
    expect(svc.getAnalyticsOverview).not.toHaveBeenCalledWith(X, expect.anything());
    await waitFor(() => expect(window.location.search).toBe(`?account=${BSKY}`));
  });

  it("resolves `?platform=` to that network's healthy channel; `account=` wins; an unknown one falls back", () => {
    const THREADS_DEAD = { id: "00000000-0000-4000-8000-0000000000c1", platform: "threads", requires_reauth: true, data_summary: { posts: 40 } } as unknown as ConnectorResponse;
    const THREADS = { id: "00000000-0000-4000-8000-0000000000c2", platform: "threads", data_summary: { posts: 0 } } as unknown as ConnectorResponse;
    const held = { id: X, platform: "x", data_summary: { posts: 42 } } as unknown as ConnectorResponse;
    const all = [held, THREADS_DEAD, THREADS];

    expect(resolveAnalyticsAccount(all, null, "threads")?.id).toBe(THREADS.id);
    expect(resolveAnalyticsAccount(all, null, "Threads")?.id).toBe(THREADS.id);
    expect(resolveAnalyticsAccount(all, THREADS_DEAD.id, "x")?.id).toBe(THREADS_DEAD.id);
    expect(resolveAnalyticsAccount(all, "gone", "threads")?.id).toBe(THREADS.id);
    expect(resolveAnalyticsAccount(all, null, "linkedin")?.id).toBe(X);
    expect(resolveAnalyticsAccount(all, null, null)?.id).toBe(X);
    expect(resolveAnalyticsAccount([THREADS_DEAD], null, "threads")?.id).toBe(THREADS_DEAD.id);
    // Old rows spell X "twitter".
    expect(resolveAnalyticsAccount([THREADS, { ...held, platform: "twitter" }], null, "x")?.id).toBe(X);
    expect(resolveAnalyticsAccount([], null, "threads")).toBeNull();
  });

  it("keeps the channel it opened on when a re-read of the accounts would default to another", async () => {
    const { result } = await loadedOnX();
    await waitFor(() => expect(window.location.search).toBe(`?account=${X}`));
    // After a refresh the list comes back in another order: the page stays on X.
    svc.listConnectors.mockResolvedValue({ connectors: [account(BSKY, "bluesky"), account(X, "x")] });

    act(() => result.current.reload());

    await waitFor(() => expect(svc.listConnectors).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(result.current.overview?.connection_id).toBe(X));
    expect(result.current.connectionId).toBe(X);
    expect(svc.getAnalyticsOverview).not.toHaveBeenCalledWith(BSKY, expect.anything());
  });

  it("writes each pick to the URL as a history entry, and Back returns to the one before", async () => {
    const { result } = await loadedOnX();

    act(() => result.current.setConnectionId(BSKY));
    expect(window.location.search).toBe(`?account=${BSKY}&days=30`);
    act(() => result.current.setPeriod(90));
    expect(window.location.search).toBe(`?account=${BSKY}&days=90`);
    await waitFor(() => expect(result.current.overview).toEqual(overview(BSKY, 90)));

    await act(async () => {
      const popped = new Promise((done) => window.addEventListener("popstate", done, { once: true }));
      window.history.back();
      await popped;
    });
    expect(window.location.search).toBe(`?account=${BSKY}&days=30`);
    expect(result.current.period).toBe(30);
    expect(result.current.connectionId).toBe(BSKY);
  });
});
