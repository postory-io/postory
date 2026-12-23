/**
 * What a platform cannot count is said, never drawn as a 0: a
 * Threads post before 2024-04-13 has no counts, Bluesky has no view counts.
 */
import { describe, expect, it } from "vitest";

import { renderWithProviders, screen } from "@/test/render";
import type { ThreadsPost } from "@/types/connector";

import { PostMetrics } from "./ConnectorPostItem";
import { hintOf } from "@/test/support/hint";

const BASE = {
  id: "p1",
  timestamp: "2026-09-09T20:10:00Z",
  likes: 4,
  replies: 1,
  reposts: 0,
  quotes: 0,
} as ThreadsPost;

describe("PostMetrics", () => {
  it("shows views for X", () => {
    renderWithProviders(<PostMetrics post={{ ...BASE, views: 1240 }} />);
    expect(screen.getByText("1.2K")).toBeInTheDocument();
    expect(screen.queryByTestId("post-views-unavailable")).toBeNull();
  });

  it("says Bluesky has no views instead of a 0", () => {
    renderWithProviders(
      <PostMetrics post={{ ...BASE, views_available: false } as ThreadsPost} />,
    );
    expect(hintOf(screen.getByTestId("post-views-unavailable"))).toBe("Bluesky has no view counts");
    expect(screen.getByText("4")).toBeInTheDocument();
  });

  it("says a post never read yet has no numbers, not zeros", () => {
    renderWithProviders(<PostMetrics post={{ ...BASE, likes: 0, views: 0, provisional: true }} platform="x" />);
    expect(screen.getByTestId("post-metrics-unread")).toHaveTextContent("No numbers yet");
    expect(screen.queryByText("0")).toBeNull();
  });

  it("gives Threads' reason on Threads alone", () => {
    renderWithProviders(
      <PostMetrics post={{ id: "x", timestamp: "2024-01-05T00:00:00Z", metrics_available: false } as ThreadsPost} platform="x" />,
    );
    expect(screen.getByTestId("post-metrics-unavailable")).toHaveTextContent("Counts unavailable for this post");
    expect(screen.queryByText(/Threads/)).toBeNull();
  });

  it("says an early Threads post has no counts", () => {
    renderWithProviders(
      <PostMetrics
        platform="threads"
        post={{ id: "t", timestamp: "2024-01-05T00:00:00Z", metrics_available: false } as ThreadsPost}
      />,
    );
    expect(screen.getByTestId("post-metrics-unavailable")).toHaveTextContent(
      "Counts unavailable for this post",
    );
  });
});
