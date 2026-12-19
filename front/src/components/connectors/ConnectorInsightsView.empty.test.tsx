import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderWithProviders } from "@/test/render";
import type { ConnectorDetailResponse, ThreadsPost } from "@/types/connector";

import { ConnectorInsightsView } from "./ConnectorInsightsView";

function detail(platform: string, posts: ThreadsPost[]): ConnectorDetailResponse {
  return {
    id: "conn-1",
    platform,
    platform_user_id: "1",
    platform_username: "reverie.studio",
    platform_display_name: "Reverie.studio",
    platform_avatar_url: null,
    bio: null,
    last_posts: posts,
    last_replies: [],
    processing_status: "completed",
    processing_error: null,
    connected_at: "2026-01-01T00:00:00Z",
    profile_insights: null,
  };
}

describe("ConnectorInsightsView empty posts", () => {
  it("says what a refresh that found nothing found, in the caller's words", () => {
    renderWithProviders(
      <ConnectorInsightsView
        data={detail("facebook", [])}
        emptyTitle="No posts in the last 90 days"
        emptyHint="Updated Nov 21 at 8:46 PM"
      />,
    );
    expect(screen.getByText("No posts in the last 90 days")).toBeVisible();
    expect(screen.getByText("Updated Nov 21 at 8:46 PM")).toBeVisible();
    expect(screen.queryByText("No posts found for this channel.")).not.toBeInTheDocument();
  });

  it("tells a TikTok channel with no posts that TikTok shares only public videos", () => {
    renderWithProviders(
      <ConnectorInsightsView
        data={detail("tiktok", [])}
        emptyTitle="No posts in the last 90 days"
        emptyHint="Post on Threads and retry analysis to build the writing profile."
      />,
    );
    expect(screen.getByText("TikTok shares only public videos.")).toBeVisible();
    expect(
      screen.getByText("Your public videos and their views, likes, comments and shares appear here."),
    ).toBeVisible();
    expect(screen.queryByText("No posts in the last 90 days")).not.toBeInTheDocument();
    expect(screen.queryByText(/Threads/)).not.toBeInTheDocument();
  });

  it("keeps the default line when the caller gives none", () => {
    renderWithProviders(<ConnectorInsightsView data={detail("x", [])} emptyHint="hint" />);
    expect(screen.getByText("No posts found for this channel.")).toBeVisible();
  });
});
