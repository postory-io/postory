/**
 * X videos have to actually play.
 *
 * The X parser stores the video THUMBNAIL in `media_urls[0]` and the playable
 * mp4 in `video_urls[0]`. `PostMedia` fed `media_urls[0]` to `<video src>`, so
 * every X video in the feed was a `<video>` element pointed at a JPEG: a dead
 * black box with controls. Threads has no `video_urls` and its `media_url` IS
 * the video, so both paths have to keep working from one component.
 */
import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

// `renderWithProviders`, not the bare `render` this file re-exports from
// testing-library: the feed rows now render `ViaAiAppChip`, which calls
// `useIntl` and throws outside an IntlProvider.
import { renderWithProviders } from "@/test/render";
import type { ConnectorDetailResponse, ThreadsPost } from "@/types/connector";

import { ConnectorInsightsView } from "./ConnectorInsightsView";

const MP4 = "https://video.twimg.com/clip.mp4";
const THUMB = "https://pbs.twimg.com/thumb.jpg";

function post(overrides: Partial<ThreadsPost>): ThreadsPost {
  return {
    id: "p1",
    text: "the run that shouldn't have worked",
    timestamp: "2026-09-09T20:10:00Z",
    media_type: "VIDEO",
    views: 1240,
    likes: 88,
    replies: 9,
    reposts: 4,
    quotes: 0,
    ...overrides,
  };
}

function detail(
  platform: string,
  posts: ThreadsPost[],
): ConnectorDetailResponse {
  return {
    id: "conn-1",
    platform,
    platform_user_id: "1",
    platform_username: "tester",
    platform_display_name: "Tester",
    platform_avatar_url: null,
    bio: null,
    last_posts: posts,
    last_replies: [],
    processing_status: "completed",
    processing_error: null,
    connected_at: "2026-01-01T00:00:00Z",
    profile_insights: null,
    reply_permission: true,
  };
}

describe("PostMedia video source", () => {
  it("plays the mp4 and shows the thumbnail as the poster on X", () => {
    const { container } = renderWithProviders(
      <ConnectorInsightsView
        data={detail("x", [post({ media_urls: [THUMB], video_urls: [MP4] })])}
      />,
    );

    const video = container.querySelector("video");
    expect(video).toHaveAttribute("src", MP4);
    expect(video).toHaveAttribute("poster", THUMB);
  });

  it("waits under a play mark and plays in place, the browser's controls only once it plays", () => {
    // Every post's lone video (MediaTile's player), the account page too.
    const { container } = renderWithProviders(
      <ConnectorInsightsView
        data={detail("x", [post({ media_urls: [THUMB], video_urls: [MP4] })])}
      />,
    );
    const play = vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
    const video = container.querySelector("video")!;
    expect(video).not.toHaveAttribute("controls");
    fireEvent.click(screen.getByTestId("media-play"));
    expect(play).toHaveBeenCalledTimes(1);
    play.mockRestore();
    fireEvent.play(video);
    expect(container.querySelector("video")).toHaveAttribute("controls");
    expect(screen.queryByTestId("media-play")).toBeNull();
  });

  it("falls back to the media url when there is no separate video url", () => {
    // Threads: `media_url` is the video itself. The `#t=0.001` fragment is the
    // only way to make a browser paint a first frame when there is no poster.
    const { container } = renderWithProviders(
      <ConnectorInsightsView
        data={detail("threads", [post({ media_url: MP4, media_urls: undefined })])}
      />,
    );

    const video = container.querySelector("video");
    expect(video).toHaveAttribute("src", `${MP4}#t=0.001`);
    expect(video).not.toHaveAttribute("poster");
  });

  it("shows a video whose file the network keeps as its cover, opening the post there", () => {
    // A network that gives the cover alone: put into `<video src>` it would be a black box.
    const cover = "https://scontent-fra3-2.xx.fbcdn.net/v/cover.jpg?oe=6B28B47D";
    const permalink = "https://www.facebook.com/reel/1000000000000001/";
    const { container } = renderWithProviders(
      <ConnectorInsightsView data={detail("facebook", [post({ media_urls: [cover], permalink })])} />,
    );
    expect(container.querySelector("video")).toBeNull();
    const image = screen.getByAltText("the run that shouldn't have worked");
    expect(image.closest("a")).toHaveAttribute("href", permalink);
    expect(container.querySelector("a .lucide-play")).not.toBeNull();
    // A cover that will not load: the unavailable tile alone, no play mark over it.
    fireEvent.error(image);
    expect(screen.getByTestId("post-media-unavailable").closest("a")).toHaveAttribute("href", permalink);
    expect(container.querySelector("a .lucide-play")).toBeNull();
  });

  it("shows the poster, not the unavailable tile, when the source cannot play", () => {
    // Bluesky: an HLS playlist a browser without native HLS refuses; its CDN
    // poster still loads (`x_data/pages_bluesky.video_links`).
    const poster = "https://video.cdn.bsky.app/hls/did:plc:abc/bafk/thumbnail.jpg";
    const playlist = "https://video.bsky.app/watch/did%3Aplc%3Aabc/bafk/playlist.m3u8";
    const { container } = renderWithProviders(
      <ConnectorInsightsView
        data={detail("bluesky", [post({ media_urls: [poster], video_urls: [playlist] })])}
      />,
    );
    const video = container.querySelector("video");
    expect(video).toHaveAttribute("src", playlist);
    fireEvent.error(video!);
    expect(container.querySelector("video")).toBeNull();
    expect(screen.getByTestId("media-image")).toHaveAttribute("src", poster);
    expect(screen.queryByTestId("post-media-unavailable")).toBeNull();
  });
});
