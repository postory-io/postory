/** The /analytics page: its empty state, Bluesky's missing views, change badges only when real, and its refresh. */
import { createIntl } from "react-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SecondaryRailProvider, useSecondaryRailSlot } from "@/components/layout/SecondaryRail";
import { fireEvent, renderWithProviders as render, screen, within } from "@/test/render";
import type { AnalyticsOverview } from "@/services/analytics";
import type { ConnectorResponse } from "@/types/connector";

import { AnalyticsView } from "./AnalyticsView";
import { followerTickLabels, followerTicks } from "./FollowersChart";
import type { AnalyticsState } from "./useAnalytics";

const refreshApi = vi.hoisted(() => ({ refresh: vi.fn(), getRun: vi.fn() }));
vi.mock("@/services/accountData", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/services/accountData")>();
  return { ...real, defaultAccountDataApi: { ...real.defaultAccountDataApi, ...refreshApi } };
});

// No gate by default (the balance plays no part); a test sets one to prove the auto-refresh waits for it.
const gateMock = vi.hoisted(() => ({ value: null as null | { creditBalance: number | null; creditsKnown: boolean } }));
vi.mock("@/contexts/CalendarGateContext", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/contexts/CalendarGateContext")>();
  return { ...real, useOptionalCalendarGate: () => gateMock.value };
});

const ID = "8b0c1d2e-0000-4000-8000-000000000001";

/** Shaped like `analytics_overview.overview` answers an X account with history (back/tests/test_analytics_overview.py). */
function xOverview(over: Partial<AnalyticsOverview> = {}): AnalyticsOverview {
  return {
    connection_id: ID,
    platform: "x",
    views_available: true,
    days: 7,
    period: { since: "2026-11-08T00:00:00+00:00", until: "2026-11-15T00:00:00+00:00", tz: "UTC" },
    history_since: "2026-10-01",
    history_incomplete: false,
    totals: { items: 4, views: 1800, likes: 18, replies: 0, reposts: 0, quotes: 0, engagement: 18 },
    averages: { views: 450, engagement: 4.5, engagement_rate_pct: 1 },
    previous: {
      totals: { items: 2, views: 900, engagement: 9 },
      change_pct: { items: 100, views: 100, engagement: 100, engagement_rate: 0 },
    },
    excluded: { no_metrics: 0, no_views: 0 },
    metrics_as_of: "2026-11-14T10:00:00+00:00",
    top_posts: [
      { id: "p1", url: "https://x.com/a/status/1", text: "post p1", text_truncated: false,
        posted_at: "2026-11-12T09:00:00+00:00", views: 900, engagement: 9, engagement_rate_pct: 1,
        media_type: "TEXT", metrics_as_of: "2026-11-14T10:00:00+00:00" },
    ],
    best_hour: { hour: 9, items: 4, avg_views: 450, avg_engagement: 4.5, engagement_rate_pct: 1 },
    by_hour: [{ hour: 9, items: 4, avg_views: 450, avg_engagement: 4.5, engagement_rate_pct: 1 }],
    formats: [{ media_type: "TEXT", items: 4, avg_views: 450, avg_engagement: 4.5, engagement_rate_pct: 1 }],
    daily: [{ date: "2026-11-12", items: 4, views: 1800, engagement: 18 }],
    account: {
      history_since: "2026-10-01", start: 50, end: 58, change: 8,
      daily: [{ date: "2026-11-09", followers: 50 }, { date: "2026-11-13", followers: 58 }],
    },
    observed: {
      history_since: "2026-10-01", history_incomplete: false, days_with_data: 2,
      gained: { views: 600, engagement: 5 },
      daily: [],
    },
    ...over,
  };
}

/** Bluesky as the service sends it: every view key null (`platform_metrics.strip_views`). */
function blueskyOverview(): AnalyticsOverview {
  const base = xOverview();
  return {
    ...base,
    platform: "bluesky",
    views_available: false,
    totals: { ...base.totals, views: null },
    averages: { views: null, engagement: 4.5, engagement_rate_pct: null },
    previous: {
      totals: { items: 2, views: null, engagement: 9 },
      change_pct: { items: 100, views: null, engagement: 100, engagement_rate: null },
    },
    top_posts: base.top_posts.map((p) => ({ ...p, views: null, engagement_rate_pct: null })),
    best_hour: { ...base.best_hour!, avg_views: null, engagement_rate_pct: null },
    by_hour: base.by_hour.map((h) => ({ ...h, avg_views: null, engagement_rate_pct: null })),
  };
}

/** Refreshed a minute ago unless a test says otherwise: no automatic refresh fires. */
function account(platform: string, refreshedAt: string | null = new Date(Date.now() - 60_000).toISOString()): ConnectorResponse {
  return {
    id: ID, platform, platform_user_id: "1", platform_username: "tester", platform_avatar_url: null,
    bio: null, processing_status: "completed", processing_error: null, processing_stage: null,
    posts_fetched_count: null, new_posts_trained: null, connected_at: "2026-10-01T00:00:00Z",
    data_summary: { posts: 4, replies: 0, last_updated_at: null, active_run: null, refreshed_at: refreshedAt },
  } as ConnectorResponse;
}

function state(overview: AnalyticsOverview, over: Partial<AnalyticsState> = {}): AnalyticsState {
  return {
    accounts: [account(overview.platform)],
    accountsError: false,
    connectionId: ID,
    period: 7,
    overview,
    loading: false,
    error: false,
    setConnectionId: vi.fn(),
    setPeriod: vi.fn(),
    retry: vi.fn(),
    reload: vi.fn(),
    ...over,
  };
}

describe("AnalyticsView", () => {
  it("shows the empty state, and what fills it, when there is no history and no post yet", () => {
    const empty = xOverview({
      history_since: null,
      history_incomplete: true,
      totals: { items: 0, views: 0, likes: 0, replies: 0, reposts: 0, quotes: 0, engagement: 0 },
      top_posts: [], by_hour: [], formats: [], daily: [], best_hour: null,
      account: { history_since: null, start: null, end: null, change: null, daily: [] },
    });
    render(<AnalyticsView state={state(empty)} />);

    const box = screen.getByTestId("analytics-empty");
    expect(within(box).getByText("No history yet")).toBeInTheDocument();
    expect(within(box).getByText(/each refresh adds a day/)).toBeInTheDocument();
    expect(screen.queryByText(/import/i)).not.toBeInTheDocument();
    expect(screen.queryByTestId("analytics-tiles")).not.toBeInTheDocument();
  });

  it("a failed switch over an empty history says so, names the period shown and offers a retry", async () => {
    const empty = xOverview({
      history_since: null,
      history_incomplete: true,
      totals: { items: 0, views: 0, likes: 0, replies: 0, reposts: 0, quotes: 0, engagement: 0 },
      top_posts: [], by_hour: [], formats: [], daily: [], best_hour: null,
      account: { history_since: null, start: null, end: null, change: null, daily: [] },
    });
    const retry = vi.fn();
    render(<AnalyticsView state={state(empty, { period: 90, error: true, retry })} />);

    const stale = screen.getByTestId("analytics-stale");
    expect(stale).toHaveTextContent("Couldn't load this period; showing the last one loaded.");
    expect(screen.getByTestId("analytics-empty")).toBeInTheDocument();
    within(stale).getByRole("button", { name: "Try again" }).click();
    expect(retry).toHaveBeenCalledTimes(1);
  });

  it("offers today, yesterday, 7, 30 and 90 days and a year, and draws no follower line for one day", () => {
    render(<AnalyticsView state={state(xOverview({ days: 1, day: "today" }), { period: "today" })} />);

    expect(screen.getAllByRole("radio").map((r) => r.textContent)).toEqual(
      ["Today", "Yesterday", "7 days", "30 days", "90 days", "1 year"],
    );
    expect(screen.getByRole("radio", { name: "Today" })).toBeChecked();
    expect(screen.getByTestId("analytics-tile-followers")).toBeInTheDocument();
    expect(screen.queryByTestId("analytics-followers")).not.toBeInTheDocument();
  });

  it("leaves the Views tile out on Bluesky, which counts no views", () => {
    render(<AnalyticsView state={state(blueskyOverview())} />);

    expect(screen.queryByTestId("analytics-tile-views")).not.toBeInTheDocument();
    expect(screen.queryByText("Not provided by Bluesky")).not.toBeInTheDocument();
    expect(screen.queryByTestId("analytics-tile-rate")).not.toBeInTheDocument();
    expect(screen.getByTestId("analytics-top-post")).not.toHaveTextContent(/views/);
    expect(screen.getByTestId("analytics-top-post")).toHaveTextContent("9 engagements");
  });

  it("shows a change badge only when the previous period is covered", () => {
    const { unmount } = render(<AnalyticsView state={state(xOverview())} />);
    expect(screen.getByTestId("analytics-tile-posts")).toHaveTextContent(/up 100% on the previous period/);
    unmount();

    // The backend nulls change_pct when the previous period starts before the held history.
    const uncovered = xOverview({
      previous: {
        totals: { items: 2, views: 900, engagement: 9 },
        change_pct: { items: null, views: null, engagement: null, engagement_rate: null },
      },
    });
    render(<AnalyticsView state={state(uncovered)} />);
    for (const key of ["posts", "views", "engagement"]) {
      const tile = screen.getByTestId(`analytics-tile-${key}`);
      expect(tile).not.toHaveTextContent(/previous period/);
      expect(tile).not.toHaveTextContent("%");
    }
  });

  it("names the day the history starts when it starts inside the period", () => {
    const young = xOverview({
      history_since: "2026-11-10",
      account: { history_since: "2026-11-10", start: 55, end: 58, change: 3,
        daily: [{ date: "2026-11-10", followers: 55 }, { date: "2026-11-13", followers: 58 }] },
    });
    render(<AnalyticsView state={state(young)} />);

    expect(screen.getByTestId("analytics-history-note")).toHaveTextContent(/^History since November 10\. /);
    expect(screen.getByTestId("analytics-tile-followers")).toHaveTextContent("Change since Nov 10");
    expect(screen.getByTestId("analytics-followers-delta")).toHaveTextContent(/^\+3up 3 followers over the period$/);
  });

  it("says a post with no numbers yet, and draws dashes, never zeros, when every post waits for them", () => {
    const nothingRead = { items: 0, views: 0, likes: 0, replies: 0, reposts: 0, quotes: 0, engagement: 0 };
    const { unmount } = render(<AnalyticsView state={state(xOverview({ totals: nothingRead, excluded: { no_metrics: 1, no_views: 0 } }))} />);
    expect(screen.getByTestId("analytics-unread-posts")).toHaveTextContent("1 post in this period has no numbers yet");
    for (const key of ["posts", "views", "engagement"]) {
      expect(screen.getByTestId(`analytics-tile-${key}`)).toHaveTextContent("—");
      expect(screen.getByTestId(`analytics-tile-${key}`)).not.toHaveTextContent("0");
    }
    unmount();

    // Some posts read: their figures stand, the others are named beside them.
    const some = render(<AnalyticsView state={state(xOverview({ excluded: { no_metrics: 2, no_views: 0 } }))} />);
    expect(screen.getByTestId("analytics-unread-posts")).toHaveTextContent("2 posts in this period have no numbers yet");
    expect(screen.getByTestId("analytics-tile-posts")).toHaveTextContent("4");
    some.unmount();

    // A period with no posts at all is a measured zero.
    render(<AnalyticsView state={state(xOverview({ totals: nothingRead }))} />);
    expect(screen.getByTestId("analytics-tile-posts")).toHaveTextContent("0");
    expect(screen.queryByTestId("analytics-unread-posts")).not.toBeInTheDocument();
  });

  it("dates a follower count that has no second reading instead of giving it a change", () => {
    const once = xOverview({
      account: { history_since: "2026-10-01", start: 58, end: 58, end_date: "2026-10-30", change: null, daily: [] },
    });
    render(<AnalyticsView state={state(once)} />);
    const tile = screen.getByTestId("analytics-tile-followers");
    expect(tile).toHaveTextContent("58");
    expect(tile).toHaveTextContent("As of Oct 30");
    expect(tile).not.toHaveTextContent(/previous period|\+0/);
  });

  it("dates a top post on the user's calendar day (period.tz), not the UTC one", () => {
    const late = (tz: string) =>
      xOverview({
        period: { since: "2026-11-18T00:00:00+00:00", until: "2026-11-25T00:00:00+00:00", tz },
        top_posts: [{ ...xOverview().top_posts[0], posted_at: "2026-11-23T23:05:00+00:00" }],
      });
    const day = () => within(screen.getByTestId("analytics-top-post")).getByText(/^Nov \d+$/).textContent;

    const { unmount } = render(<AnalyticsView state={state(late("Europe/Warsaw"))} />);
    expect(day()).toBe("Nov 24");
    unmount();
    render(<AnalyticsView state={state(late("UTC"))} />);
    expect(day()).toBe("Nov 23");
  });
});

/** Image 2 posts at 7 per post, Carousel 1 at 5, Text 4 at 1.5: 7 posts in all. */
const MIXED_FORMATS: AnalyticsOverview["formats"] = [
  { media_type: "IMAGE", items: 2, avg_views: 300, avg_engagement: 7, engagement_rate_pct: 2.3 },
  { media_type: "CAROUSEL", items: 1, avg_views: 250, avg_engagement: 5, engagement_rate_pct: 2 },
  { media_type: "TEXT", items: 4, avg_views: 200, avg_engagement: 1.5, engagement_rate_pct: 0.8 },
];

/** The shell's slot beside the page, as AppShell wires it: the page's Channels panel portals there. */
function Shell({ children }: { children: React.ReactNode }) {
  const { setTarget, api } = useSecondaryRailSlot();
  return (
    <SecondaryRailProvider value={api}>
      <div ref={setTarget} />
      <div>{children}</div>
    </SecondaryRailProvider>
  );
}

describe("AnalyticsView's Channels panel", () => {
  const realMatchMedia = window.matchMedia;
  const OTHER = "8b0c1d2e-0000-4000-8000-000000000002";
  afterEach(() => {
    window.matchMedia = realMatchMedia;
    localStorage.clear();
  });
  const renderAt = (wide: boolean, over: Partial<AnalyticsState> = {}) => {
    window.matchMedia = ((query: string) => ({
      matches: wide, media: query, onchange: null,
      addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {}, dispatchEvent: () => false,
    })) as never;
    const second = { ...account("threads"), id: OTHER, platform_username: "second" } as ConnectorResponse;
    const st = state(xOverview(), { accounts: [account("x"), second], ...over });
    render(<Shell><AnalyticsView state={st} /></Shell>);
    return st;
  };

  it("is pinned open from lg: the accounts alone, a click shows that account", () => {
    const st = renderAt(true);
    expect(screen.getByTestId("analytics-panel")).toHaveAttribute("data-state", "pinned");
    expect(screen.queryByTestId("channel-panel-row-all")).not.toBeInTheDocument();
    expect(screen.getByTestId(`channel-panel-row-${ID}`)).toHaveAttribute("aria-current", "true");
    fireEvent.click(screen.getByTestId(`channel-panel-row-${OTHER}`));
    expect(st.setConnectionId).toHaveBeenCalledWith(OTHER);
    // The panel names the account: the filters row does not repeat it.
    expect(screen.queryByTestId("analytics-account")).not.toBeInTheDocument();
  });

  it("collapsed (below lg, or the user's choice), the filters row names the shown account", () => {
    renderAt(false);
    expect(screen.getByTestId("analytics-panel")).toHaveAttribute("data-state", "collapsed");
    expect(screen.getByTestId("analytics-account")).toHaveTextContent("tester");
  });
});

describe("AnalyticsView formats and freshness", () => {
  afterEach(() => vi.useRealTimers());

  it("names both figures of a format row: its share of all posts and engagements per post", () => {
    render(<AnalyticsView state={state(xOverview({ formats: MIXED_FORMATS }))} />);

    expect(screen.getByTestId("analytics-format-IMAGE")).toHaveTextContent(
      /^Image2 posts · 29% of all posts7 engagements\/post$/,
    );
    expect(screen.getByTestId("analytics-format-CAROUSEL")).toHaveTextContent(
      /^Carousel1 post · 14% of all posts5 engagements\/post$/,
    );
  });
});

describe("AnalyticsView's refresh", () => {
  afterEach(() => {
    refreshApi.refresh.mockReset();
    refreshApi.getRun.mockReset();
    gateMock.value = null;
  });

  it("shows the exact last-updated time beside Refresh now, and starts nothing on open", () => {
    const stale = new Date(Date.now() - 2 * 24 * 60 * 60 * 1000).toISOString();
    gateMock.value = { creditBalance: 50, creditsKnown: true };
    render(<AnalyticsView state={state(xOverview(), { accounts: [account("x", stale)] })} />);
    expect(screen.getByTestId("channel-refreshed-at")).toHaveTextContent(/^Last updated .+ at \d{1,2}:\d{2}/);
    expect(screen.getByTestId("channel-refresh-button")).toHaveTextContent(/^Refresh now$/);
    expect(screen.getByTestId("channel-refresh-bar")).not.toHaveTextContent(/credit|paid|charged/i);
    expect(refreshApi.refresh).not.toHaveBeenCalled();
  });

  it("refreshes on a press, as trigger analytics, says so and re-reads when it lands", async () => {
    const { toast } = await import("sonner");
    const success = vi.spyOn(toast, "success");
    const reload = vi.fn();
    const stale = new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString();
    refreshApi.refresh.mockResolvedValue({
      run_id: "r1", status: "completed", cached: false, joined: false, refreshed_at: stale,
      next_free_at: null, credits_charged: 1,
      run: { id: "r1", kind: "refresh", trigger: "analytics", status: "completed", credits_charged: 1 },
    });
    render(<AnalyticsView state={state(xOverview(), { accounts: [account("x", stale)], reload })} />);
    expect(refreshApi.refresh).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId("channel-refresh-button"));
    await vi.waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
    expect(refreshApi.refresh).toHaveBeenCalledTimes(1);
    expect(refreshApi.refresh.mock.calls[0][1]).toMatchObject({ trigger: "analytics" });
    expect(success).toHaveBeenCalledWith("Data updated", expect.anything());
    success.mockRestore();
  });

  it("opens the buy-credits dialog on a press without credits, never a refresh", () => {
    gateMock.value = { creditBalance: 0, creditsKnown: true };
    render(<AnalyticsView state={state(xOverview())} />);
    expect(screen.getByTestId("channel-refresh-button")).toHaveTextContent(/^Refresh now$/);
    fireEvent.click(screen.getByTestId("channel-refresh-button"));
    expect(refreshApi.refresh).not.toHaveBeenCalled();
  });
});

describe("followerTicks", () => {
  it("puts round gridlines around the readings", () => {
    expect(followerTicks(341, 367)).toEqual([340, 350, 360, 370]);
    expect(followerTicks(1197, 1383)).toEqual([1150, 1200, 1250, 1300, 1350, 1400]);
    expect(followerTicks(50, 50)).toEqual([49, 50, 51]);
  });
});

describe("followerTickLabels", () => {
  const intl = createIntl({ locale: "en" });
  const labels = (min: number, max: number) => followerTickLabels(intl, followerTicks(min, max));

  it("never repeats a label: 12,340 to 12,345 reads in full, not five 12.3K", () => {
    expect(labels(12340, 12345)).toEqual(["12,338", "12,340", "12,342", "12,344", "12,346"]);
  });

  it("stays compact past 10,000 when the step tells the ticks apart, with the decimals it needs", () => {
    expect(labels(12000, 16000)).toEqual(["11K", "12K", "13K", "14K", "15K", "16K", "17K"]);
    expect(labels(1_200_000, 1_400_000)).toEqual(["1.15M", "1.2M", "1.25M", "1.3M", "1.35M", "1.4M", "1.45M"]);
    for (const [min, max] of [[99_998, 100_003], [1_234_000, 1_236_000], [999_990, 1_000_010]]) {
      const out = labels(min, max);
      expect(new Set(out).size).toBe(out.length);
    }
    expect(labels(1240, 1260)).toEqual(["1,235", "1,240", "1,245", "1,250", "1,255", "1,260", "1,265"]);
  });
});

it("shows granted TikTok account stats and a reconnect for unavailable video data", () => {
  const overview = xOverview({platform: "tiktok", account: {end: 0, daily: [{date: "2026-11-12", followers: 0}]}});
  const channel = {...account("tiktok"), capability_states: {analytics: "available", archive: "needs_reconnect"}} as ConnectorResponse;
  render(<AnalyticsView state={state(overview, {accounts: [channel]})} />);
  expect(screen.getByText("Followers")).toBeInTheDocument();
  expect(screen.getByRole("button", {name: "Reconnect TikTok to see video analytics"})).toBeInTheDocument();
  expect(screen.queryByText("post p1")).not.toBeInTheDocument();
});
