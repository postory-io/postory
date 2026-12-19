import { beforeEach, describe, expect, test, vi } from "vitest";

import { renderWithProviders, screen } from "@/test/render";
import * as stats from "@/services/deliveryStats";

import { PostStatsPanel } from "./PostStatsPanel";

vi.mock("@/services/deliveryStats", () => ({ getDeliveryStats: vi.fn() }));

const day = (date: string, views: number | null, engagement: number) => ({
  date, views, likes: null, replies: null, reposts: null, quotes: null, engagement,
});

function base(over: Partial<stats.DeliveryStats> = {}): stats.DeliveryStats {
  return {
    scheduledPostId: "sp", platform: "x", viewsAvailable: true, metricsAvailable: true,
    totals: { views: 5400, likes: 31, replies: 6, reposts: 3, quotes: 1 },
    metricsAsOf: "2026-07-20T00:00:00Z", days: 30,
    daily: [day("2026-07-18", 1000, 10), day("2026-07-19", 3000, 20), day("2026-07-20", 5400, 41)],
    historySince: "2026-07-18",
    ...over,
  };
}

beforeEach(() => vi.clearAllMocks());

describe("a published card's stats", () => {
  test("X: views, likes, replies, reposts, the sparkline, since when, and the way to analytics", async () => {
    vi.mocked(stats.getDeliveryStats).mockResolvedValue(base());
    renderWithProviders(<PostStatsPanel scheduledPostId="sp" connectionId="conn-1" onBack={vi.fn()} />);
    expect(await screen.findByTestId("post-stats-views")).toHaveTextContent("5.4K");
    expect(screen.getByTestId("post-stats-likes")).toHaveTextContent("31");
    expect(screen.getByTestId("post-stats-replies")).toHaveTextContent("6");
    expect(screen.getByTestId("post-stats-reposts")).toHaveTextContent("3");
    expect(screen.getByTestId("post-stats-sparkline")).toBeInTheDocument();
    expect(screen.getByTestId("post-stats-history-since")).toHaveTextContent("History since July 18");
    expect(screen.getByTestId("post-stats-analytics-link")).toHaveAttribute("href", "/analytics?account=conn-1");
    expect(stats.getDeliveryStats).toHaveBeenCalledWith("sp");
  });

  test("with no account known, analytics opens on its default channel", async () => {
    vi.mocked(stats.getDeliveryStats).mockResolvedValue(base());
    renderWithProviders(<PostStatsPanel scheduledPostId="sp" connectionId={null} onBack={vi.fn()} />);
    expect(await screen.findByTestId("post-stats-views")).toBeInTheDocument();
    expect(screen.getByTestId("post-stats-analytics-link")).toHaveAttribute("href", "/analytics");
  });

  test("Bluesky shows no views tile", async () => {
    vi.mocked(stats.getDeliveryStats).mockResolvedValue(
      base({ platform: "bluesky", viewsAvailable: false, totals: { views: null, likes: 2, replies: 1, reposts: 0, quotes: 0 } }),
    );
    renderWithProviders(<PostStatsPanel scheduledPostId="sp" connectionId="conn-1" onBack={vi.fn()} />);
    expect(await screen.findByTestId("post-stats-likes")).toHaveTextContent("2");
    expect(screen.queryByTestId("post-stats-views")).toBeNull();
    expect(screen.getByTestId("post-stats-sparkline")).toBeInTheDocument();
  });

  test("no numbers yet says so", async () => {
    vi.mocked(stats.getDeliveryStats).mockResolvedValue(base({ metricsAvailable: false, totals: null, daily: [], historySince: null }));
    renderWithProviders(<PostStatsPanel scheduledPostId="sp" connectionId="conn-1" onBack={vi.fn()} />);
    expect(await screen.findByTestId("post-stats-empty")).toBeInTheDocument();
    expect(screen.queryByTestId("post-stats-sparkline")).toBeNull();
  });

  test("no numbers yet points to the channel's Data page, where a refresh reads them", async () => {
    vi.mocked(stats.getDeliveryStats).mockResolvedValue(base({ metricsAvailable: false, totals: null, daily: [], historySince: null }));
    renderWithProviders(<PostStatsPanel scheduledPostId="sp" connectionId="conn-1" onBack={vi.fn()} />);
    expect(await screen.findByTestId("post-stats-empty")).toHaveTextContent("No numbers yet. Refresh the channel's data to read them.");
    expect(screen.getByTestId("post-stats-refresh-link")).toHaveAttribute("href", "/accounts/conn-1/data");
  });

  test("a failed read says so", async () => {
    vi.mocked(stats.getDeliveryStats).mockRejectedValue(new Error("boom"));
    renderWithProviders(<PostStatsPanel scheduledPostId="sp" connectionId="conn-1" onBack={vi.fn()} />);
    expect(await screen.findByText("Couldn't load the stats. Try again later.")).toBeInTheDocument();
  });
});
