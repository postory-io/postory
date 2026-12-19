import { afterEach, describe, expect, it } from "vitest";

import { setNetworksCatalog } from "@/lib/networkLimits";
import { networksCatalog } from "@/test/factories/networks";
import { renderWithProviders, screen } from "@/test/render";
import type { ConnectorDetailResponse } from "@/types/connector";

import { ConnectorInsightsProfileHeader } from "./ConnectorInsightsProfileHeader";

function detail(
  platform: string,
  profile_insights: ConnectorDetailResponse["profile_insights"],
): ConnectorDetailResponse {
  return {
    id: "c-1",
    platform,
    platform_user_id: "1",
    platform_username: "someone",
    platform_display_name: "Some One",
    platform_avatar_url: null,
    connected_at: "2026-10-01T00:00:00Z",
    profile_insights,
  } as ConnectorDetailResponse;
}

describe("ConnectorInsightsProfileHeader", () => {
  afterEach(() => setNetworksCatalog(null));

  it("shows a TikTok creator's bio and links its web profile (user.info.profile)", () => {
    renderWithProviders(
      <ConnectorInsightsProfileHeader
        data={{
          ...detail("tiktok", {
            followers_count: 5,
            following_count: 2,
            posts_count: 0,
            profile_url: "https://vm.tiktok.com/ZM123/",
            profile_web_url: "https://www.tiktok.com/@someone",
          }),
          bio: "Cats and coffee",
        }}
      />,
    );
    expect(screen.getByText("Cats and coffee")).toBeVisible();
    expect(screen.getByRole("link", { name: "View TikTok profile" })).toHaveAttribute(
      "href",
      "https://www.tiktok.com/@someone",
    );
  });

  it("falls back to TikTok's profile_url, and shows no link or bio block when neither exists", () => {
    const { unmount } = renderWithProviders(
      <ConnectorInsightsProfileHeader
        data={detail("tiktok", { followers_count: 5, following_count: 2, posts_count: 0, profile_url: "https://www.tiktok.com/@old" })}
      />,
    );
    expect(screen.getByRole("link", { name: "View TikTok profile" })).toHaveAttribute("href", "https://www.tiktok.com/@old");
    unmount();
    // TikTok's profile_deep_link is a vm.tiktok.com short link; with no web link it is the link.
    const short = renderWithProviders(
      <ConnectorInsightsProfileHeader
        data={detail("tiktok", {
          followers_count: 5,
          following_count: 2,
          posts_count: 0,
          profile_url: "https://vm.tiktok.com/ZN8mXRWLV/",
          profile_web_url: null,
        })}
      />,
    );
    expect(screen.getByRole("link", { name: "View TikTok profile" })).toHaveAttribute("href", "https://vm.tiktok.com/ZN8mXRWLV/");
    short.unmount();
    renderWithProviders(
      <ConnectorInsightsProfileHeader
        data={{
          ...detail("tiktok", {
            followers_count: 5,
            following_count: 2,
            posts_count: 0,
            profile_url: "snssdk1233://user/profile/1",
            profile_web_url: null,
          }),
          bio: "",
        }}
      />,
    );
    expect(screen.queryByTestId("tiktok-profile-link")).not.toBeInTheDocument();
  });

  it("labels X engagement as a saved profile-post snapshot", () => {
    renderWithProviders(
      <ConnectorInsightsProfileHeader
        data={detail("x", {
          followers_count: 56,
          following_count: 143,
          tweet_count: 200,
          views: 100,
          likes: 12,
          replies: 3,
          reposts: 2,
          quotes: 1,
        })}
      />,
    );
    expect(screen.getByText("Synced post engagement")).toBeVisible();
    expect(screen.getByText("Totals across your latest synced posts. Followers as of the last refresh.")).toBeVisible();
    expect(screen.getByText(/Profile counts · 56 followers/)).toBeVisible();
  });

  it("shows Bluesky's real counts and no Views or Shares tile", () => {
    renderWithProviders(
      <ConnectorInsightsProfileHeader
        data={detail("bluesky", {
          followers_count: 120,
          following_count: 80,
          posts_count: 40,
          views: 0,
          likes: 31,
          replies: 7,
          reposts: 5,
          quotes: 2,
        })}
      />,
    );

    expect(screen.getByTestId("profile-metrics-bluesky")).toBeVisible();
    expect(screen.queryByText("Views")).not.toBeInTheDocument();
    expect(screen.queryByText("Shares")).not.toBeInTheDocument();
    expect(screen.getByText("Reposts")).toBeVisible();
    expect(screen.getByText("Quotes")).toBeVisible();
    expect(screen.getByText(/80\s+following/)).toBeVisible();
    expect(screen.getByText("Synced post engagement")).toBeVisible();
    expect(screen.getByText("Totals across your latest synced posts. Followers as of the last refresh.")).toBeVisible();
    expect(screen.getByText(/Profile counts · 120 followers/)).toBeVisible();
  });

  it("keeps Threads' views and shares", () => {
    renderWithProviders(
      <ConnectorInsightsProfileHeader
        data={detail("threads", {
          followers_count: 120,
          views: 900,
          likes: 31,
          replies: 7,
          reposts: 5,
          quotes: 2,
          shares: 3,
        })}
      />,
    );

    expect(screen.getByText("Views")).toBeVisible();
    expect(screen.getByText("Shares")).toBeVisible();
    expect(screen.getByText("Synced post engagement")).toBeVisible();
    expect(screen.getByText("Totals across your latest synced posts. Followers as of the last refresh.")).toBeVisible();
    expect(screen.getByText(/Profile counts · 120 followers/)).toBeVisible();
  });

  it("shows every count the refresh read for Instagram, and a Page bare", () => {
    setNetworksCatalog(networksCatalog());
    const { unmount } = renderWithProviders(
      <ConnectorInsightsProfileHeader
        data={detail("instagram", { followers_count: 120, following_count: 80, posts_count: 34 })}
      />,
    );
    expect(screen.getByText(/^120 followers · 80 following · 34 posts$/)).toBeVisible();
    expect(screen.getByText("@someone")).toBeVisible();
    unmount();

    renderWithProviders(
      <ConnectorInsightsProfileHeader
        data={{
          ...detail("facebook", { followers_count: 6100, following_count: null, posts_count: null }),
          platform_username: "reverie.studio",
        }}
      />,
    );
    expect(screen.getByText(/^6.1K followers$/)).toBeVisible();
    expect(screen.getByText("reverie.studio")).toBeVisible();
    expect(screen.queryByText("@reverie.studio")).not.toBeInTheDocument();
  });
});
