import { beforeEach, describe, expect, test, vi } from "vitest";

import * as api from "./api";
import { getDeliveryStats } from "./deliveryStats";

vi.mock("./api", () => ({ apiRequest: vi.fn() }));

const wire = {
  scheduled_post_id: "sp", platform: "x", views_available: true, metrics_available: true,
  totals: { views: 1, likes: 0, replies: 0, reposts: 0, quotes: 0 }, metrics_as_of: null,
  days: 30, daily: [], history_since: null,
};

beforeEach(() => vi.clearAllMocks());

describe("getDeliveryStats", () => {
  test("two asks while one is in flight make one request", async () => {
    let resolve!: (v: typeof wire) => void;
    vi.mocked(api.apiRequest).mockReturnValue(new Promise((r) => { resolve = r; }));
    const a = getDeliveryStats("sp");
    const b = getDeliveryStats("sp");
    resolve(wire);
    expect((await a).viewsAvailable).toBe(true);
    expect(await b).toEqual(await a);
    expect(api.apiRequest).toHaveBeenCalledTimes(1);
    expect(api.apiRequest).toHaveBeenCalledWith("/api/v1/scheduled-posts/sp/stats?days=30");
  });

  test("a later open asks again", async () => {
    vi.mocked(api.apiRequest).mockResolvedValue(wire);
    await getDeliveryStats("sp");
    await getDeliveryStats("sp");
    expect(api.apiRequest).toHaveBeenCalledTimes(2);
  });
});
