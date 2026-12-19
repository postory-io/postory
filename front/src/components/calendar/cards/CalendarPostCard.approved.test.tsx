/**
 * A calendar card that shows approved copy has to SAY the copy is approved.
 *
 * `calendarTimelineItems` puts what the row will actually SEND in
 * `contentPreview`, which for an AI-app row is the frozen snapshot and not the
 * draft. Without a marker the card shows that text as if it were the draft: the
 * user edits the draft, sees the edit in the composer, and still gets the
 * approved text posted. A web-created row must be untouched by all of this.
 */
import { describe, expect, test, vi } from "vitest";

import { calendarPostItem, makeScheduledPost } from "@/test/factories";
import { renderWithProviders, screen } from "@/test/render";
import { scheduledPostToTimelineItem } from "@/lib/calendarTimelineItems";
import { deliveryPartsOf } from "../move/PostPeek";

import { CalendarPostCard, type CalendarPostCardLayout } from "./CalendarPostCard";

const APPROVED_NOTE =
  "Sends this copy as scheduled. Edit the post here in Postory and your edit goes out instead.";

function renderCard(
  layout: CalendarPostCardLayout,
  overrides: Parameters<typeof calendarPostItem>[0] = {},
) {
  return renderWithProviders(
    <CalendarPostCard
      item={calendarPostItem(overrides)}
      layout={layout}
      onClick={vi.fn()}
    />,
  );
}

/** The frozen snapshot the MCP handshake writes, as the wire sends it. */
const approvedDelivery = (appName: string | null = "Claude") => ({
  confirmedAt: "2026-09-13T09:00:00Z",
  parts: [{ content: "the approved text", mediaIds: [] }],
  content: "the approved text",
  isThread: false,
  topicTag: null,
  communityId: null,
  shareWithFollowers: true,
  isGhost: false,
  source: "mcp",
  clientKind: "ai_app" as const,
  clientLabel: appName,
});

describe("the frozen flag reaches the timeline item", () => {
  test("the mapper carries the app name, and nothing for a web row", () => {
    const frozen = scheduledPostToTimelineItem(
      makeScheduledPost({
        createdVia: "mcp",
        postContent: "the edited draft",
        postParts: ["the edited draft"],
        approvedDelivery: approvedDelivery(),
      }),
    );
    expect(frozen.approvedDelivery).toEqual({ clientKind: "ai_app", clientLabel: "Claude", source: "mcp" });
    // The preview is the approved copy, which is exactly why it needs marking.
    expect(frozen.contentPreview).toBe("the approved text");

    expect(scheduledPostToTimelineItem(makeScheduledPost()).approvedDelivery).toBeNull();
  });

  test("the card draws the approved attachments in their approved order, not the draft's", () => {
    // A TikTok confirmation that reordered the photos: the draft keeps a, b; TikTok gets b, a.
    const photo = (id: string) => ({ id, publicUrl: `https://cdn.test/${id}.jpg`, mediaType: "image" as const });
    const row = makeScheduledPost({
      postMedia: [photo("a"), photo("b")] as never,
      approvedDelivery: {
        ...approvedDelivery(null),
        source: "web",
        parts: [{ content: "the approved text", mediaIds: ["b", "a"], media: [photo("b"), photo("a")] as never }],
      },
    });
    const item = scheduledPostToTimelineItem(row);
    expect(item.media?.map((m) => m.url)).toEqual(["https://cdn.test/b.jpg", "https://cdn.test/a.jpg"]);
    expect(item.previewMedia?.url).toBe("https://cdn.test/b.jpg");
    // A row that is not frozen keeps the draft's order.
    const draft = scheduledPostToTimelineItem(makeScheduledPost({ postMedia: [photo("a"), photo("b")] as never }));
    expect(draft.media?.map((m) => m.url)).toEqual(["https://cdn.test/a.jpg", "https://cdn.test/b.jpg"]);
  });

  test("once published, the card and the peek draw the order it sent", () => {
    // As the publisher leaves a TikTok photo post: published, its reordered snapshot kept.
    const photo = (id: string) => ({ id, publicUrl: `https://cdn.test/${id}.jpg`, mediaType: "image" as const });
    const sent = {
      ...approvedDelivery(null),
      source: "web",
      parts: [{ content: "the approved text", mediaIds: ["b", "a"], media: [photo("b"), photo("a")] as never }],
    };
    const row = makeScheduledPost({ status: "published", postMedia: [photo("a"), photo("b")] as never, approvedDelivery: sent });
    const item = scheduledPostToTimelineItem(row);
    expect(item.status).toBe("published");
    expect(item.media?.map((m) => m.url)).toEqual(["https://cdn.test/b.jpg", "https://cdn.test/a.jpg"]);
    expect(item.previewMedia?.url).toBe("https://cdn.test/b.jpg");
    expect(deliveryPartsOf(row)[0].media.map((m) => m.id)).toEqual(["b", "a"]);
    // A published web row with no snapshot keeps the draft's order.
    const web = makeScheduledPost({ status: "published", postMedia: [photo("a"), photo("b")] as never });
    expect(scheduledPostToTimelineItem(web).media?.map((m) => m.url)).toEqual(["https://cdn.test/a.jpg", "https://cdn.test/b.jpg"]);
    expect(deliveryPartsOf(web)[0].media.map((m) => m.id)).toEqual(["a", "b"]);
  });
});

describe("a frozen row on a calendar card", () => {
  test("Day (rich) names the app and says the draft will not change it", () => {
    renderCard("rich", {
      contentPreview: "the approved text",
      approvedDelivery: { clientKind: "ai_app", clientLabel: "Claude" },
    });

    expect(screen.getByText("Scheduled by Claude")).toBeInTheDocument();
    expect(screen.getByText(APPROVED_NOTE)).toBeInTheDocument();
  });

  test("Day (rich) with thread parts already live says an edit won't change the rest", () => {
    renderCard("rich", {
      status: "failed",
      publishedPartCount: 1,
      approvedDelivery: { clientKind: "ai_app", clientLabel: "Claude" },
    });

    expect(
      screen.getByText(
        "Part of this is already live. The rest goes out as approved, and editing the post won’t change it.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(APPROVED_NOTE)).not.toBeInTheDocument();
  });

  test.each(["cancelled", "skipped", "published"] as const)(
    "a %s approved row carries no marker in any layout",
    (status) => {
      for (const layout of ["row", "card", "rich"] as const) {
        const { unmount } = renderCard(layout, {
          status,
          approvedDelivery: { clientKind: "ai_app", clientLabel: "Claude" },
        });
        expect(screen.queryByText(/Scheduled by/)).not.toBeInTheDocument();
        expect(screen.queryByLabelText(/Scheduled by/)).not.toBeInTheDocument();
        expect(screen.queryByText(APPROVED_NOTE)).not.toBeInTheDocument();
        unmount();
      }
    },
  );

  test.each(["card", "row"] as const)("a Week / Month %s carries the glyph alone, labelled", (layout) => {
    renderCard(layout, { approvedDelivery: { clientKind: "ai_app", clientLabel: "Claude" } });

    expect(screen.getByLabelText("Scheduled by Claude")).toBeInTheDocument();
    expect(screen.queryByText("Scheduled by Claude")).not.toBeInTheDocument();
    expect(screen.queryByText(APPROVED_NOTE)).not.toBeInTheDocument();
  });

  test("says 'an AI app' rather than invent a name the grant lost", () => {
    renderCard("rich", { approvedDelivery: { clientKind: null, clientLabel: null } });

    expect(screen.getByText("Scheduled by an AI agent")).toBeInTheDocument();
  });
});

describe("a normal row", () => {
  test("a TikTok row the user confirmed in Postory (source web) carries no AI-agent marker", () => {
    const item = scheduledPostToTimelineItem(
      makeScheduledPost({ approvedDelivery: { ...approvedDelivery(null), source: "web", clientKind: null } }),
    );
    for (const layout of ["row", "card", "rich"] as const) {
      const { unmount } = renderCard(layout, { approvedDelivery: item.approvedDelivery });
      expect(screen.queryByText(/Scheduled by/)).not.toBeInTheDocument();
      expect(screen.queryByLabelText(/Scheduled by/)).not.toBeInTheDocument();
      expect(screen.queryByText(APPROVED_NOTE)).not.toBeInTheDocument();
      unmount();
    }
  });

  test("looks exactly as it did — no marker in any layout", () => {
    for (const layout of ["row", "card", "rich"] as const) {
      const { unmount } = renderCard(layout);
      expect(screen.queryByText(/Scheduled by/)).not.toBeInTheDocument();
      expect(screen.queryByLabelText(/Scheduled by/)).not.toBeInTheDocument();
      unmount();
    }
  });

  test("a draft card carries no marker either", () => {
    renderCard("rich", { postStatus: "draft" });
    expect(screen.queryByText(/Scheduled by/)).not.toBeInTheDocument();
  });
});
