/**
 * Instagram and Facebook on the calendar: the card leads
 * with media where the catalog says `media_first`, badges a post type other
 * than a plain post (a Reel, a Story), names a Facebook Page bare, and the peek
 * draws the same preview the composer did — all from the catalog, no network list.
 */
import { beforeEach, describe, expect, test, vi } from "vitest";

import { calendarPostItem } from "@/test/factories/calendar";
import { networksCatalog } from "@/test/factories/networks";
import { renderWithProviders, screen } from "@/test/render";
import { setNetworksCatalog } from "@/lib/networkLimits";
import type { CalendarMedia, CalendarPostItem } from "@/types/calendar";

import { PostPeek } from "../move/PostPeek";
import { CalendarPostCard, type CalendarPostCardLayout } from "./CalendarPostCard";

const gate = vi.hoisted(() => ({ blockWrite: vi.fn(() => false) }));
vi.mock("@/contexts/CalendarGateContext", () => ({ useCalendarGate: () => gate, useOptionalCalendarGate: () => gate }));
vi.mock("@/services/posts", () => ({ duplicatePost: vi.fn(), unschedulePost: vi.fn(), updatePostStatus: vi.fn(), getPost: vi.fn() }));
vi.mock("@/services/postLabels", () => ({
  listPostLabels: vi.fn(async () => ({ labels: [], colors: [], defaultColor: "spot" })),
  createPostLabel: vi.fn(), attachPostLabel: vi.fn(), detachPostLabel: vi.fn(),
}));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

beforeEach(() => setNetworksCatalog(networksCatalog()));

const photo: CalendarMedia = { url: "https://cdn.test/1.jpg", mediaType: "image" };

const instagram = (o: Partial<CalendarPostItem> = {}) =>
  calendarPostItem({ socialConnectionPlatform: "instagram", socialConnectionUsername: "janetroe", media: [photo], ...o });
const facebook = (o: Partial<CalendarPostItem> = {}) =>
  calendarPostItem({ socialConnectionPlatform: "facebook", socialConnectionUsername: "Reverie.studio", ...o });

function card(item: CalendarPostItem, layout: CalendarPostCardLayout) {
  return renderWithProviders(<CalendarPostCard item={item} layout={layout} onClick={vi.fn()} />);
}

const before = (a: Element, b: Element) => !!(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);

describe("the calendar card", () => {
  test("badges a Reel or a Story in every layout, never a plain post", () => {
    for (const layout of ["row", "card", "rich"] as const) {
      const { unmount } = card(instagram({ postType: "reel" }), layout);
      expect(screen.getByTestId("card-post-type")).toHaveTextContent(/^Reel$/);
      unmount();
    }
    card(instagram({ postType: "post" }), "card");
    expect(screen.queryByTestId("card-post-type")).toBeNull();
  });

  test("leads with the thumbnail on Instagram, keeps it last on X", () => {
    const { container, unmount } = card(instagram(), "row");
    expect(before(container.querySelector("[data-testid=card-media]")!, screen.getByText("hello world"))).toBe(true);
    unmount();
    const x = card(calendarPostItem({ media: [photo] }), "row");
    expect(before(screen.getByText("hello world"), x.container.querySelector("[data-testid=card-media]")!)).toBe(true);
  });

  test("names a Facebook Page bare and an Instagram account with @", () => {
    const { unmount } = card(facebook(), "rich");
    expect(screen.getByText("Reverie.studio")).toBeInTheDocument();
    expect(screen.queryByText("@Reverie.studio")).toBeNull();
    unmount();
    card(instagram(), "rich");
    expect(screen.getByText("@janetroe")).toBeInTheDocument();
  });
});

describe("the peek", () => {
  const del = { kind: null, label: "", busy: false, start: vi.fn() };
  const peek = (item: CalendarPostItem) =>
    renderWithProviders(
      <PostPeek item={item} onOpen={vi.fn()} onDuplicate={vi.fn()} duplicateBusy={false} del={del} />,
    );
  // A "Publish now" delivery reads no row: the card's own excerpt is the post.
  const sent = { delivery: "direct" as const, status: "published" as const, id: "direct:t1" };

  // The peek draws the network's own card, the one the composer previewed and the share link shows.
  test("draws each network's own card with its post type: an Instagram story, a Facebook reel, an X post", () => {
    const { unmount } = peek(instagram({ ...sent, postType: "story" }));
    expect(screen.getByTestId("network-post-card")).toHaveAttribute("data-network", "instagram");
    expect(screen.getByTestId("network-post-card")).toHaveAttribute("data-post-type", "story");
    expect(screen.queryByTestId("media-first-preview")).toBeNull();
    unmount();
    const fb = peek(facebook({ ...sent, postType: "reel" }));
    expect(screen.getByTestId("network-post-card")).toHaveAttribute("data-post-type", "reel");
    expect(screen.queryByTestId("feed-post-preview")).toBeNull();
    expect(screen.queryByText("@Reverie.studio")).toBeNull();
    fb.unmount();
    peek(calendarPostItem(sent));
    expect(screen.getByTestId("network-post-card")).toHaveAttribute("data-network", "x");
    expect(screen.getAllByText("@tester").length).toBeGreaterThan(0);
  });

  // A grid card has no status hint, so the peek is where a thread
  // stopped part-way says so (`stoppedPartwayMessage`, the Day card's line).
  test("says a published thread stopped part-way, and nothing on a clean one", () => {
    const stopped = { ...sent, isThread: true, partCount: 3, publishedPartCount: 1, failureCode: "ai_app_not_authorized" };
    const { unmount } = peek(calendarPostItem(stopped));
    expect(screen.getByTestId("post-peek-stopped")).toHaveTextContent(
      "Stopped after 1 part: the AI agent that sent it may no longer publish.",
    );
    unmount();
    peek(calendarPostItem({ ...stopped, failureCode: null }));
    expect(screen.queryByTestId("post-peek-stopped")).toBeNull();
  });
});
