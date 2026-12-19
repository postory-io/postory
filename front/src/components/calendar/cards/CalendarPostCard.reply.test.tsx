/**
 * A calendar card that can publish a REPLY has to say it is a reply.
 *
 * The card shows `contentPreview` and carries inline Publish now / Schedule
 * controls, so "Thanks! The scheduler does the heavy lifting" went out from the
 * calendar with nothing saying it answers @someone. The marker is the compact
 * `ReplyTargetLine`: one line, no quoted text, no nested link (the whole card is
 * a click target). An ordinary card must be untouched.
 */
import { describe, expect, test, vi } from "vitest";

import { calendarPostItem, makePost, makeScheduledPost } from "@/test/factories";
import { renderWithProviders, screen } from "@/test/render";
import {
  draftPostToTimelineItem,
  scheduledPostToTimelineItem,
} from "@/lib/calendarTimelineItems";

import { CalendarPostCard, type CalendarPostCardLayout } from "./CalendarPostCard";

const target = {
  id: "1949000000000000001",
  url: "https://x.com/someone/status/1949000000000000001",
  author: "someone",
  text: "How are you getting that much reach without ads?",
};

function renderCard(
  layout: CalendarPostCardLayout,
  overrides: Parameters<typeof calendarPostItem>[0] = {},
) {
  return renderWithProviders(
    <CalendarPostCard item={calendarPostItem(overrides)} layout={layout} onClick={vi.fn()} />,
  );
}

describe("the reply target reaches the timeline item", () => {
  test("a scheduled delivery carries it, and an ordinary one has no key at all", () => {
    const reply = scheduledPostToTimelineItem(makeScheduledPost({ replyTo: target }));
    expect(reply.replyTo).toEqual(target);

    expect("replyTo" in scheduledPostToTimelineItem(makeScheduledPost())).toBe(false);
  });

  test("a draft card carries it too — drafts are published from the calendar", () => {
    const reply = draftPostToTimelineItem(makePost({ replyTo: target }));
    expect(reply.replyTo).toEqual(target);

    expect("replyTo" in draftPostToTimelineItem(makePost())).toBe(false);
  });
});

describe("a reply on a calendar card", () => {
  test("names the handle on Week and Day cards, without quoting the reply back", () => {
    for (const layout of ["card", "rich"] as const) {
      const { unmount } = renderCard(layout, { replyTo: target });

      expect(screen.getByText("Replying to @someone")).toBeInTheDocument();
      // Compact: the quoted text and the "View on X" link stay on the post card.
      expect(screen.queryByText(/reach without ads/)).not.toBeInTheDocument();
      expect(screen.queryByRole("link", { name: "View on X" })).not.toBeInTheDocument();
      unmount();
    }
  });

  test("a one-line row says it with a labelled glyph", () => {
    renderCard("row", { replyTo: target });

    expect(screen.getByLabelText("Replying to @someone")).toBeInTheDocument();
    expect(screen.queryByText(/reach without ads/)).not.toBeInTheDocument();
  });

  test("falls back to the generic label when the target's author is unknown", () => {
    renderCard("card", { replyTo: { ...target, author: null } });

    expect(screen.getByText("Replying to a reply on X")).toBeInTheDocument();
  });

  test("a draft card marks it as well", () => {
    renderCard("rich", { postStatus: "draft", replyTo: target });

    expect(screen.getByText("Replying to @someone")).toBeInTheDocument();
  });
});

describe("an ordinary post card", () => {
  test("looks exactly as it did — no marker in any layout", () => {
    for (const layout of ["row", "card", "rich"] as const) {
      const { unmount } = renderCard(layout);

      expect(screen.queryByTestId("reply-target-line")).not.toBeInTheDocument();
      expect(screen.queryByText(/Replying to/)).not.toBeInTheDocument();
      unmount();
    }
  });
});
