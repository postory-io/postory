/**
 * The calendar's post card: where a post came from (its header), where it
 * goes (network logos, one card for a post on several accounts), its status
 * icon and time at its foot, its media,
 * its tags, a repeating series, a delivery deleted from its platform, and the
 * "⋯" menu that holds open / duplicate / reschedule / share / tags / stats /
 * delete — per account on a group.
 */
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { archivedItem, calendarPostItem, cancelledPost, draftItem, failedPost, publishedPost } from "@/test/factories/calendar";
import { renderWithProviders, screen, userEvent, within } from "@/test/render";
import * as posts from "@/services/posts";
import { makePost } from "@/test/factories/posts";
import * as scheduled from "@/services/scheduled-posts";
import { ApiError } from "@/services/api";
import { rowsOf as rowsOfGroup, toGroupItem } from "@/lib/calendarGroups";
import type { CalendarMedia, CalendarPostItem } from "@/types/calendar";

import { CalendarPostCard, type CalendarPostCardLayout } from "./CalendarPostCard";
import { cardMenuOptions } from "./CardActionsMenu";
import { formatDuration } from "./CardMedia";
import { hasSourceBadge } from "./PostSourceBadge";
import { hintOf } from "@/test/support/hint";
import { setNetworksCatalog } from "@/lib/networkLimits";
import { networksCatalog } from "@/test/factories/networks";

const gate = vi.hoisted(() => ({ blockWrite: vi.fn(() => false), blockDraft: vi.fn(() => false) }));
vi.mock("@/contexts/CalendarGateContext", () => ({ useCalendarGate: () => gate, useOptionalCalendarGate: () => gate }));
// getPost: Publish now reads the post to price its X root link.
vi.mock("@/services/posts", () => ({ duplicatePost: vi.fn(), unschedulePost: vi.fn(), updatePostStatus: vi.fn(), deletePost: vi.fn(), getPost: vi.fn() }));
vi.mock("@/services/scheduled-posts", async (orig) => {
  const actual = await orig<typeof import("@/services/scheduled-posts")>();
  return { ...actual, updateScheduledPost: vi.fn(actual.updateScheduledPost), listPostRows: vi.fn(actual.listPostRows) };
});
vi.mock("@/services/postLabels", () => ({
  listPostLabels: vi.fn(async () => ({ labels: [], colors: [], defaultColor: "spot" })),
  createPostLabel: vi.fn(), attachPostLabel: vi.fn(), detachPostLabel: vi.fn(),
}));
vi.mock("@/services/deliveryStats", () => ({
  getDeliveryStats: vi.fn(async () => ({
    scheduledPostId: "sp", platform: "x", viewsAvailable: true, metricsAvailable: true,
    totals: { views: 1200, likes: 30, replies: 4, reposts: 2, quotes: 0 },
    metricsAsOf: null, days: 30, daily: [], historySince: "2026-07-01",
  })),
}));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

beforeEach(() => {
  vi.clearAllMocks();
  gate.blockWrite.mockReturnValue(false);
  gate.blockDraft.mockReturnValue(false);
  vi.mocked(posts.getPost).mockResolvedValue(makePost());
});

const LABEL = { id: "l1", name: "Launch", color: "spot" };

function card(item: CalendarPostItem, layout: CalendarPostCardLayout = "card", extra: Partial<Parameters<typeof CalendarPostCard>[0]> = {}) {
  return renderWithProviders(<CalendarPostCard item={item} layout={layout} onClick={vi.fn()} {...extra} />);
}

/** One post at one instant on X, Threads and Bluesky. */
function threeNetworkGroup(o: Partial<CalendarPostItem> = {}) {
  const postId = "post-1";
  const at = "2026-07-15T09:00:00Z";
  return toGroupItem([
    calendarPostItem({ id: "sp-bsky", postId, scheduledAt: at, socialConnectionPlatform: "bluesky", socialConnectionUsername: "me.bsky.social", ...o }),
    calendarPostItem({ id: "sp-x", postId, scheduledAt: at, socialConnectionPlatform: "x", socialConnectionUsername: "me", ...o }),
    calendarPostItem({ id: "sp-threads", postId, scheduledAt: at, socialConnectionPlatform: "threads", socialConnectionUsername: "me", ...o }),
  ]);
}

const image = (i: number): CalendarMedia => ({ url: `https://cdn.test/${i}.jpg`, mediaType: "image" });

describe("the source header and the status icon", () => {
  test("web gets no source badge in a meta row; an API key, an AI app, a repeat copy and an RSS draft get one", () => {
    expect(hasSourceBadge("web")).toBe(false);
    expect(hasSourceBadge(null)).toBe(false);
    for (const via of ["api", "mcp", "repeat", "rss"]) expect(hasSourceBadge(via)).toBe(true);
  });

  test("a post the user wrote reads You, on its own near-white", () => {
    for (const via of ["web", "duplicate", null] as const) {
      for (const layout of ["card", "rich"] as const) {
        const { unmount } = card(calendarPostItem({ createdVia: via }), layout);
        const head = screen.getByTestId("card-source");
        expect(head).toHaveAttribute("data-source", "manual");
        expect(head).toHaveStyle({ background: "var(--source-manual)", color: "var(--source-manual-ink)" });
        expect(head).toHaveTextContent(/^You$/);
        expect(hintOf(screen.getByTestId("card-source-name"))).toBe("Added by you");
        unmount();
      }
    }
  });

  test("Postory's agent is lime with dark ink; an AI app its brand colour; API, RSS and Repeat a calm tint each", () => {
    const cases: [Partial<CalendarPostItem>, string, string, Record<string, string>][] = [
      [{ createdVia: "chat" }, "agent", "Agent", { background: "var(--spot)", color: "var(--spot-ink)" }],
      [{ createdVia: "mcp", clientKind: "ai_app", clientLabel: "ChatGPT" }, "ai_app", "ChatGPT", { background: "#10A37F" }],
      [{ createdVia: "mcp", clientKind: "ai_app", clientLabel: "Claude" }, "ai_app", "Claude", { background: "#D97757" }],
      [{ createdVia: "api", clientKind: "api_key" }, "api", "API", { background: "var(--surface-lavender)" }],
      [{ createdVia: "rss" }, "rss", "RSS", { background: "var(--surface-sage)" }],
      [{ createdVia: "repeat" }, "repeat", "Repeat", { background: "var(--surface-mint)" }],
    ];
    for (const [o, kind, words, style] of cases) {
      const { unmount } = card(calendarPostItem(o));
      const head = screen.getByTestId("card-source");
      expect(head).toHaveAttribute("data-source", kind);
      expect(head).toHaveTextContent(words);
      expect(head).toHaveStyle(style);
      unmount();
    }
  });

  test("the source names the exact client on hover, on a card and on a compact row", () => {
    const cases: [Partial<CalendarPostItem>, string][] = [
      [{ createdVia: "mcp", clientKind: "ai_app", clientLabel: "Claude Code" }, "Claude Code"],
      [{ createdVia: "mcp", clientKind: "ai_app", clientLabel: "Grok Bot" }, "Grok Bot"],
      [{ createdVia: "mcp", clientKind: "ai_app", clientLabel: "ChatGPT" }, "ChatGPT"],
      [{ createdVia: "mcp", clientKind: "ai_app", clientLabel: "claude-ai (desktop)" }, "Claude · claude-ai (desktop)"],
      [{ createdVia: "mcp", clientKind: "ai_app", clientLabel: null }, "An AI agent"],
      [{ createdVia: "api", clientKind: "api_key", clientLabel: "n8n" }, "API key · n8n"],
      [{ createdVia: "chat" }, "Postory agent (Studio)"],
      [{ createdVia: "session" }, "Postory agent (session)"],
      [{ createdVia: "rss", clientLabel: "Our blog" }, "RSS · Our blog"],
      [{ createdVia: "repeat" }, "A copy made by a repeating post"],
      [{ createdVia: "web" }, "Added by you"],
    ];
    for (const [o, title] of cases) {
      for (const layout of ["card", "row"] as const) {
        const { unmount } = card(calendarPostItem(o), layout);
        const mark = screen.getByTestId(layout === "row" ? "card-source-mark" : "card-source-name");
        expect(hintOf(mark), `${layout} ${title}`).toBe(title);
        unmount();
      }
    }
  });

  test("no status strip: the time and a status icon sit at the card's foot, the word on hover", () => {
    for (const layout of ["card", "rich", "row"] as const) {
      const { unmount } = card(calendarPostItem({ createdVia: "web", startTime: "14:30:00" }), layout);
      expect(screen.queryByTestId("card-cap")).toBeNull();
      expect(screen.queryByTestId("card-status-edge")).toBeNull();
      expect(screen.getByTestId("card-time")).toHaveTextContent(/2:30/);
      const icon = screen.getByTestId("card-status-icon");
      expect(icon).toHaveAttribute("data-status", "scheduled");
      expect(icon).toHaveAttribute("aria-label", "Scheduled");
      expect(hintOf(icon)).toBe("Scheduled");
      if (layout !== "row") expect(screen.getByTestId("card-foot").contains(icon)).toBe(true);
      unmount();
    }
  });

  test("each status has its icon and word: Draft, Reminder, Overdue, Publishing, Published, Failed, Cancelled, Skipped, Archived", () => {
    const cases: [CalendarPostItem, string, RegExp][] = [
      [draftItem(), "draft", /^Draft$/],
      [calendarPostItem({ mode: "reminder", scheduledAt: "2099-01-01T09:00:00Z" }), "reminder", /^Reminder$/],
      [calendarPostItem({ mode: "reminder", scheduledAt: "2020-01-01T09:00:00Z" }), "overdue", /^Overdue$/],
      [calendarPostItem({ status: "publishing" }), "publishing", /^Publishing$/],
      [publishedPost(), "published", /^Published$/],
      [failedPost("client_error"), "failed", /^Failed · /],
      [cancelledPost(), "cancelled", /^Cancelled$/],
      [calendarPostItem({ status: "skipped" }), "skipped", /^Skipped$/],
      [archivedItem(), "archived", /^Archived$/],
    ];
    for (const [item, kind, word] of cases) {
      const { unmount } = card(item);
      const icon = screen.getByTestId("card-status-icon");
      expect(icon).toHaveAttribute("data-status", kind);
      expect(icon.getAttribute("aria-label")).toMatch(word);
      unmount();
    }
  });

  test("a scheduled post's icon breathes a halo; a failed card is ringed red", () => {
    const { unmount } = card(calendarPostItem());
    expect(screen.getByTestId("card-status-icon").querySelector(".animate-ping")).not.toBeNull();
    unmount();
    card(failedPost("rate_limited"));
    expect(screen.getByTestId("card-status-icon").querySelector(".animate-ping")).toBeNull();
    expect(screen.getByTestId("calendar-post-card").className).toMatch(/ring-block/);
  });

  test("a Month row: the source mark, the time, the networks and the status icon, its failure on hover", () => {
    card(failedPost("rate_limited"), "row");
    expect(screen.queryByTestId("card-source")).toBeNull();
    expect(screen.getByTestId("card-source-mark")).toBeInTheDocument();
    expect(screen.getByTestId("card-networks")).toBeInTheDocument();
    expect(hintOf(screen.getByTestId("card-status-icon"))).toMatch(/^Failed · .*posting limit/);
  });

  test("the network logos say the handle and the network on hover, one logo per network", () => {
    // A row stacks two logos, then "+1".
    card(threeNetworkGroup(), "row");
    const nets = screen.getByTestId("card-networks");
    expect(hintOf(nets)).toBe("@me · X/Twitter, @me · Threads, @me.bsky.social · Bluesky");
    expect([...nets.querySelectorAll("[data-platform]")].map((b) => b.getAttribute("data-platform"))).toEqual(["x", "threads"]);
    expect(nets.querySelector("[data-more]")).toHaveTextContent("+1");
  });

  test("a card's foot leads with the accounts' avatars, every account by handle on hover", () => {
    card(threeNetworkGroup());
    const avatars = screen.getByTestId("card-avatars");
    expect(screen.getByTestId("card-foot").contains(avatars)).toBe(true);
    expect(hintOf(avatars)).toBe("@me · X/Twitter, @me · Threads, @me.bsky.social · Bluesky");
  });

  test("the menu sits at the source header's right, the time and status at the foot's", () => {
    for (const layout of ["card", "rich"] as const) {
      const { unmount } = card(calendarPostItem({ labels: [LABEL] }), layout);
      const trigger = screen.getByTestId("card-actions-trigger");
      expect(screen.getByTestId("card-source").contains(trigger)).toBe(true);
      expect(screen.getByTestId("card-foot").contains(trigger)).toBe(false);
      expect(screen.getByTestId("card-foot").contains(screen.getByTestId("card-time"))).toBe(true);
      unmount();
    }
  });

  test("a draft with no account yet says so, by name and on hover", () => {
    const { unmount } = card(draftItem(), "card");
    expect(hintOf(screen.getByTestId("card-no-account"))).toBe("No channel yet");
    expect(screen.getByTestId("card-no-account-word")).toHaveTextContent("No channel");
    unmount();
    card(draftItem({ socialConnectionId: "c1", socialConnectionUsername: "me", socialConnectionPlatform: "x" }), "card");
    expect(screen.queryByTestId("card-no-account-word")).toBeNull();
  });
});

describe("one post on several accounts", () => {
  test("is one card with three accounts, in network order", () => {
    card(threeNetworkGroup());
    expect(screen.getAllByTestId("calendar-post-card")).toHaveLength(1);
    const root = screen.getByTestId("calendar-post-card");
    expect(root).toHaveAttribute("data-row-ids", "sp-x sp-threads sp-bsky");
    expect(hintOf(screen.getByTestId("card-avatars"))).toBe("@me · X/Twitter, @me · Threads, @me.bsky.social · Bluesky");
  });

  test("the worst status wins: one failed account makes the card failed", () => {
    const g = toGroupItem([
      calendarPostItem({ id: "a", postId: "p", status: "published", socialConnectionPlatform: "x" }),
      calendarPostItem({ id: "b", postId: "p", status: "failed", socialConnectionPlatform: "bluesky" }),
    ]);
    card(g);
    expect(screen.getByTestId("card-status-icon")).toHaveAttribute("data-status", "failed");
  });

  test("a group whose accounts carry their own copy says so", () => {
    const g = toGroupItem([
      calendarPostItem({ id: "a", postId: "p", contentPreview: "long copy for X", socialConnectionPlatform: "x" }),
      calendarPostItem({ id: "b", postId: "p", contentPreview: "short for Bluesky", socialConnectionPlatform: "bluesky" }),
    ]);
    card(g);
    expect(screen.getByTestId("card-variant-marker")).toHaveAttribute("aria-label", "Edited per channel");
  });

  test("Day lists each account with its own actions", () => {
    card(threeNetworkGroup(), "rich", { onChanged: vi.fn() });
    const rows = screen.getByTestId("card-account-rows");
    expect(within(rows).getAllByRole("listitem")).toHaveLength(3);
    expect(within(rows).getAllByRole("button", { name: /Cancel/ })).toHaveLength(3);
  });

  test("the menu lists the accounts, and stats and delete act per published account", async () => {
    const g = threeNetworkGroup({ status: "published", hasPlatformIds: true, platformPostUrl: "https://x.com/me/status/1" });
    card(g);
    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    const menu = await screen.findByTestId("card-actions-menu");
    expect(within(within(menu).getByTestId("card-menu-accounts")).getAllByRole("listitem")).toHaveLength(3);
    const deletes = within(menu).getAllByTestId("card-menu-delete-platform");
    expect(deletes.map((d) => d.textContent)).toEqual([
      "Delete from X · @me",
      "Delete from Threads · @me",
      "Delete from Bluesky · @me.bsky.social",
    ]);
    expect(within(menu).getAllByTestId("card-menu-stats")).toHaveLength(3);
  });
});

describe("media", () => {
  test("one image is a cover; five read as a 2×2 mosaic with +1", () => {
    const { unmount } = card(calendarPostItem({ media: [image(1)] }));
    expect(screen.getByTestId("card-media")).toHaveAttribute("data-count", "1");
    expect(screen.queryByTestId("card-media-more")).toBeNull();
    unmount();
    card(calendarPostItem({ media: [1, 2, 3, 4, 5].map(image) }));
    expect(screen.getByTestId("card-media-more")).toHaveTextContent("+1");
  });

  test("a video shows its length, a GIF its tag", () => {
    const { unmount } = card(
      calendarPostItem({ media: [{ url: "https://cdn.test/v.mp4", mediaType: "video", durationSeconds: 68 }] }),
    );
    expect(screen.getByTestId("card-media-duration")).toHaveTextContent("1:08");
    unmount();
    card(calendarPostItem({ media: [{ url: "https://cdn.test/a.gif", mediaType: "image", gif: true }] }));
    expect(screen.getByTestId("card-media-gif")).toHaveTextContent("GIF");
  });

  test("durations read as clock times", () => {
    expect(formatDuration(8)).toBe("0:08");
    expect(formatDuration(3725)).toBe("1:02:05");
  });

  test("a row keeps a thumbnail, never the mosaic", () => {
    card(calendarPostItem({ media: [1, 2].map(image) }), "row");
    expect(screen.getByTestId("card-media")).toHaveAttribute("data-count", "2");
    expect(screen.queryByTestId("card-media-more")).toBeNull();
  });

  test("a thread says how many parts it has", () => {
    card(calendarPostItem({ partCount: 5 }));
    expect(screen.getByTestId("card-thread-chip")).toHaveAttribute("aria-label", "5 parts");
  });
});

describe("repeat origin, tags and platform deletion", () => {
  test("Day says how often the series repeats and until when", () => {
    card(calendarPostItem({ repeatInterval: "1d", repeatUntil: "2026-08-01T00:00:00Z" }), "rich");
    expect(screen.getByTestId("repeat-note")).toHaveTextContent(/Repeats daily · until/);
  });

  test("tags are dots at the source header's right, named on hover; no footer dots", () => {
    const item = calendarPostItem({ labels: [LABEL, { id: "l2", name: "Q3", color: "block" }] });
    for (const layout of ["rich", "card"] as const) {
      const { unmount } = card(item, layout);
      const labels = within(screen.getByTestId("card-source")).getByTestId("card-source-labels");
      expect(hintOf(labels)).toBe("Launch, Q3");
      expect(within(labels).getAllByTestId("label-dot")).toHaveLength(2);
      expect(screen.getAllByTestId("label-dot")).toHaveLength(2);
      unmount();
    }
  });

  test("a Month row keeps its label dots", () => {
    card(calendarPostItem({ labels: [{ id: "l2", name: "Q3", color: "surface-mint" }, LABEL] }), "row");
    expect(screen.getAllByTestId("label-dot")).toHaveLength(2);
  });

  test("a delivery deleted from its platform reads so, with no dead link", () => {
    card(publishedPost(undefined, { platformDeleted: true }), "rich");
    expect(screen.getByTestId("card-status-icon")).toHaveAttribute("data-status", "deleted");
    expect(hintOf(screen.getByTestId("card-status-icon"))).toBe("Deleted from X");
    expect(screen.queryByRole("link")).toBeNull();
  });

  test("a live published post links to it on Day", () => {
    card(publishedPost("https://x.com/me/status/1"), "rich");
    expect(screen.getByRole("link", { name: "View on X" })).toHaveAttribute("href", "https://x.com/me/status/1");
  });
});

describe("card menu", () => {
  test("stats and delete from the platform only on a live published post", () => {
    expect(cardMenuOptions(publishedPost())).toMatchObject({ canStats: true, canDeleteFromPlatform: true, canReschedule: false });
    expect(cardMenuOptions(publishedPost(undefined, { platformDeleted: true }))).toMatchObject({ canStats: false, canDeleteFromPlatform: false });
    expect(cardMenuOptions(calendarPostItem())).toMatchObject({ canStats: false, canDeleteFromPlatform: false, canReschedule: true });
  });

  test("a reminder marked published by hand has nothing to delete on the platform", () => {
    const byHand = publishedPost(null as unknown as string, { mode: "reminder", hasPlatformIds: undefined, socialConnectionPlatform: "bluesky" });
    expect(cardMenuOptions(byHand)).toMatchObject({ canDeleteFromPlatform: false, canStats: false });
    card(byHand, "rich", { onChanged: vi.fn(), onDuplicate: vi.fn() });
    expect(screen.queryByRole("button", { name: "Delete from Bluesky" })).toBeNull();
  });

  test("a Publish now card can be deleted from the platform but has no scheduled stats", () => {
    expect(cardMenuOptions(publishedPost(undefined, { id: "direct:t1", delivery: "direct" })))
      .toMatchObject({ canStats: false, canDeleteFromPlatform: true });
    expect(cardMenuOptions(draftItem())).toMatchObject({ canStats: false, canReschedule: false });
  });

  test("opens without opening the composer, and a published card's stats show inside it", async () => {
    const onClick = vi.fn();
    card(publishedPost(), "card", { onClick });
    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    const menu = await screen.findByTestId("card-actions-menu");
    expect(onClick).not.toHaveBeenCalled();
    expect(within(menu).getByTestId("card-menu-delete-platform")).toHaveTextContent("Delete from X");
    await userEvent.click(within(menu).getByTestId("card-menu-stats"));
    expect(await screen.findByTestId("post-stats-views")).toHaveTextContent("1.2K");
    expect(onClick).not.toHaveBeenCalled();
  });

  test("a scheduled card has no stats; Open hands the card to the composer", async () => {
    const item = calendarPostItem();
    const onClick = vi.fn();
    card(item, "card", { onClick });
    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    const menu = await screen.findByTestId("card-actions-menu");
    expect(within(menu).queryByTestId("card-menu-stats")).toBeNull();
    expect(within(menu).getByTestId("card-menu-reschedule")).toHaveTextContent("Reschedule");
    await userEvent.click(within(menu).getByTestId("card-menu-open"));
    expect(onClick).toHaveBeenCalledWith(item);
  });

  test("the trigger: Day's always in sight, a Week card's on touch too; a row has none, its peek is its menu (#18)", () => {
    for (const layout of ["row", "card", "rich"] as const) {
      const { unmount } = card(calendarPostItem(), layout);
      if (layout === "row") {
        expect(screen.queryByTestId("card-actions-trigger")).toBeNull();
      } else {
        const trigger = screen.getByTestId("card-actions-trigger");
        if (layout === "rich") expect(trigger.className).not.toContain("opacity-0");
        else expect(trigger.className).toContain("[@media(hover:none)]:opacity-100");
      }
      unmount();
    }
  });

  test("Duplicate makes a draft and opens it", async () => {
    vi.mocked(posts.duplicatePost).mockResolvedValue({ id: "new-post" } as Awaited<ReturnType<typeof posts.duplicatePost>>);
    const onDuplicate = vi.fn();
    const onChanged = vi.fn();
    card(publishedPost(), "card", { onDuplicate, onChanged });
    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    await userEvent.click(await screen.findByTestId("card-menu-duplicate"));
    await vi.waitFor(() => expect(onDuplicate).toHaveBeenCalledWith("new-post"));
    expect(onChanged).toHaveBeenCalled();
  });

  test("a locked plan duplicates nothing", async () => {
    gate.blockDraft.mockReturnValue(true);
    card(publishedPost());
    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    await userEvent.click(await screen.findByTestId("card-menu-duplicate"));
    expect(posts.duplicatePost).not.toHaveBeenCalled();
  });

  test("Delete does what the card's own buttons do: a draft to Archive, a settled row removed after a confirm", async () => {
    const onChanged = vi.fn();
    const draft = draftItem({ postId: "pd" });
    const d = card(draft, "card", { onChanged });
    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    const del = within(await screen.findByTestId("card-actions-menu")).getByTestId("card-menu-delete");
    expect(del).toHaveTextContent("Move to Archive");
    await userEvent.click(del);
    await vi.waitFor(() => expect(posts.updatePostStatus).toHaveBeenCalledWith("pd", "archived", "draft"));
    expect(onChanged).toHaveBeenCalledWith({ id: draft.id, removed: true });
    d.unmount();

    card(calendarPostItem({ status: "failed" }), "card", { onChanged });
    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    const remove = within(await screen.findByTestId("card-actions-menu")).getByTestId("card-menu-delete");
    expect(remove).toHaveTextContent("Remove post");
    await userEvent.click(remove);
    expect(await screen.findByText("Remove this post?")).toBeInTheDocument();
  });

  test("a scheduled card's menu reads Cancel schedule; a published one has none", async () => {
    const s = card(calendarPostItem());
    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    expect(within(await screen.findByTestId("card-actions-menu")).getByTestId("card-menu-delete")).toHaveTextContent("Cancel schedule");
    s.unmount();
    card(publishedPost());
    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    expect(within(await screen.findByTestId("card-actions-menu")).queryByTestId("card-menu-delete")).toBeNull();
  });

  // No way to cancel a post on X, Threads and Bluesky from the
  // calendar — "Move to Drafts" did not read as cancel, and its confirm said
  // "2 other deliveries" counted from an arbitrary row.
  test("Cancel schedule on a three-network card asks once, naming every channel, and drops what it read", async () => {
    const onChanged = vi.fn();
    const group = threeNetworkGroup();
    vi.mocked(scheduled.listPostRows).mockResolvedValue(
      rowsOfGroup(group).map((r) => ({ id: r.id, postId: r.postId, status: "pending", socialConnectionPlatform: r.socialConnectionPlatform })) as never,
    );
    vi.mocked(posts.unschedulePost).mockResolvedValue({ status: "draft" } as never);
    card(group, "card", { onChanged });
    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    await userEvent.click(within(await screen.findByTestId("card-actions-menu")).getByTestId("card-menu-delete"));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("Cancel this post's schedule?");
    expect(dialog).toHaveTextContent(
      "It won't go out on X, Threads, and Bluesky. The post moves to Drafts with everything kept, so you can schedule it again.",
    );
    expect(posts.unschedulePost).not.toHaveBeenCalled();
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel schedule" }));
    await vi.waitFor(() => expect(posts.unschedulePost).toHaveBeenCalledWith("post-1", ["sp-x", "sp-threads", "sp-bsky"]));
    expect(onChanged).toHaveBeenCalledWith({ id: group.id, postId: "post-1", removed: true });
    const { toast } = await import("sonner");
    expect(toast.success).toHaveBeenCalledWith("Schedule cancelled — moved to Drafts");
  });

  test("share preview sits in the menu, never inline on a draft or a scheduled row", async () => {
    for (const item of [draftItem(), calendarPostItem()]) {
      const { unmount } = card(item, "rich", { onChanged: vi.fn() });
      expect(screen.queryByRole("button", { name: "Share preview" })).toBeNull();
      await userEvent.click(screen.getByTestId("card-actions-trigger"));
      expect(within(await screen.findByTestId("card-actions-menu")).getByTestId("card-menu-share")).toHaveTextContent("Share preview");
      unmount();
    }
  });
});

describe("Day's card: its moves are the ⋯'s, by name", () => {
  test("a scheduled card on Day has no row of icons; its menu publishes now through a confirm", async () => {
    card(calendarPostItem(), "rich", { onChanged: vi.fn() });
    expect(screen.queryByRole("button", { name: /^Cancel on|^Publish now$/ })).toBeNull();
    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    await userEvent.click(screen.getByTestId("card-menu-publish-now"));
    expect(await screen.findByRole("alertdialog")).toHaveTextContent("Publish now?");
  });

  test("a draft's Move to Archive (its own icon, never the trash) archives at once, like the Drafts tab's, and the calendar refetches", async () => {
    vi.mocked(posts.updatePostStatus).mockResolvedValue(undefined as never);
    const item = draftItem();
    const onClick = vi.fn();
    const onChanged = vi.fn();
    card(item, "rich", { onClick, onChanged });
    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    const archive = screen.getByTestId("card-menu-delete");
    expect(archive).toHaveTextContent("Move to Archive");
    expect(archive.className).not.toContain("text-block-text");
    await userEvent.click(archive);
    await vi.waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(posts.updatePostStatus).toHaveBeenCalledWith(item.postId, "archived", "draft");
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(onClick).not.toHaveBeenCalled();
  });

  test("an approved failed account's Reschedule and Retry open the composer on that account, never the group's first", async () => {
    const approved = { clientKind: "ai_app" as const, clientLabel: "Claude" };
    const item = toGroupItem([
      calendarPostItem({ id: "sp-x", postId: "post-1", socialConnectionPlatform: "x" }),
      calendarPostItem({ id: "sp-threads", postId: "post-1", socialConnectionPlatform: "threads", status: "failed", approvedDelivery: approved }),
    ]);
    const onClick = vi.fn();
    card(item, "rich", { onClick, onChanged: vi.fn() });
    const threads = screen.getByTestId("card-account-rows").querySelector<HTMLElement>("[data-row-id=sp-threads]")!;
    await userEvent.click(within(threads).getByRole("button", { name: "Reschedule" }));
    expect(onClick).toHaveBeenLastCalledWith(expect.objectContaining({ id: "sp-threads" }));
    // Retry asks the server first; its approved_copy_review opens the composer.
    vi.mocked(scheduled.updateScheduledPost).mockRejectedValueOnce(
      new ApiError(409, "approved", { body: { detail: "approved", code: "approved_copy_review" } }),
    );
    await userEvent.click(within(threads).getByRole("button", { name: "Retry" }));
    await vi.waitFor(() => expect(onClick).toHaveBeenCalledTimes(2));
    expect(scheduled.updateScheduledPost).toHaveBeenCalledWith("sp-threads", expect.objectContaining({ keepApprovedCopy: true }));
    expect(onClick).toHaveBeenLastCalledWith(expect.objectContaining({ id: "sp-threads" }));
  });

  test("a scheduled card's menu has no Move to Archive; a locked plan archives nothing", async () => {
    const { unmount } = card(calendarPostItem(), "rich", { onChanged: vi.fn() });
    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    expect(screen.queryByText("Move to Archive")).toBeNull();
    unmount();
    gate.blockDraft.mockReturnValue(true);
    card(draftItem(), "rich", { onChanged: vi.fn() });
    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    await userEvent.click(screen.getByTestId("card-menu-delete"));
    expect(posts.updatePostStatus).not.toHaveBeenCalled();
  });
});

describe("an archived card (the Archive filter): the List's archived card's moves, never a draft's", () => {
  const menuRows = () => within(screen.getByTestId("card-actions-menu")).getAllByRole("button").map((b) => b.dataset.testid);

  test("its menu opens, duplicates, takes tags, goes Back to Draft or deletes for good — no publish, schedule, approval or share", async () => {
    card(archivedItem({ postId: "pa" }), "rich", { onChanged: vi.fn() });
    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    expect(menuRows()).toEqual(["card-menu-open", "card-menu-duplicate", "card-menu-tags", "card-menu-restore", "card-menu-delete"]);
    expect(screen.queryByTestId("card-menu-share")).toBeNull();
    expect(screen.queryByTestId("card-menu-review")).toBeNull();
    expect(screen.getByTestId("card-menu-restore")).toHaveTextContent(/^Back to Draft$/);
    expect(screen.getByTestId("card-menu-delete")).toHaveTextContent(/^Delete permanently$/);
    expect(screen.getByTestId("card-menu-delete").className).toContain("text-block-text");
    expect(screen.queryByTestId("card-client-review")).toBeNull();
  });

  test("Back to Draft restores it only while it is still archived, and the calendar repaints", async () => {
    vi.mocked(posts.updatePostStatus).mockResolvedValue(undefined as never);
    const item = archivedItem({ postId: "pa" });
    const onChanged = vi.fn();
    card(item, "card", { onChanged });
    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    await userEvent.click(screen.getByTestId("card-menu-restore"));
    await vi.waitFor(() => expect(posts.updatePostStatus).toHaveBeenCalledWith("pa", "draft", "archived"));
    expect(onChanged).toHaveBeenCalledWith({ id: item.id, removed: true });
  });

  test("a post restored elsewhere meanwhile says so, and the calendar reads again", async () => {
    vi.mocked(posts.updatePostStatus).mockRejectedValue(new ApiError(409, "changed", { body: { detail: "changed", code: "post_status_changed" } }));
    const onChanged = vi.fn();
    card(archivedItem(), "card", { onChanged });
    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    await userEvent.click(screen.getByTestId("card-menu-restore"));
    await vi.waitFor(() => expect(onChanged).toHaveBeenCalledWith(undefined));
    const { toast } = await import("sonner");
    expect(toast).toHaveBeenCalledWith("This post is no longer in the Archive — the calendar is up to date now");
  });

  test("Delete permanently asks first, names the records it drops, and deletes by the Archive's guard", async () => {
    vi.mocked(scheduled.listPostRows).mockResolvedValue([{ status: "cancelled", publishedPartCount: 0 }] as never);
    vi.mocked(posts.deletePost).mockResolvedValue(undefined);
    const item = archivedItem({ postId: "pa" });
    const onChanged = vi.fn();
    card(item, "card", { onChanged });
    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    await userEvent.click(screen.getByTestId("card-menu-delete"));
    expect(await screen.findByText("Delete this post?")).toBeInTheDocument();
    expect(await screen.findByText(/This also deletes 1 delivery record/)).toBeInTheDocument();
    expect(posts.deletePost).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    await vi.waitFor(() => expect(posts.deletePost).toHaveBeenCalledWith("pa", { undeliveredOnly: true }));
    expect(onChanged).toHaveBeenCalledWith({ id: item.id, removed: true });
  });

  test("never moves: no Reschedule, and it reads dashed, as a card with no delivery", () => {
    card(archivedItem(), "card");
    const root = screen.getByTestId("calendar-post-card");
    expect(root.className).toContain("border-dashed");
    expect(cardMenuOptions(archivedItem()).canReschedule).toBe(false);
  });
});

describe("state chrome", () => {
  test("a draft is dashed, a failed card ringed red, a published one muted", () => {
    const { unmount } = card(draftItem());
    expect(screen.getByTestId("calendar-post-card").className).toContain("border-dashed");
    unmount();
    const f = card(calendarPostItem({ status: "failed" }));
    expect(screen.getByTestId("calendar-post-card").className).toContain("ring-block");
    f.unmount();
    card(publishedPost());
    expect(screen.getByTestId("calendar-post-card").className).toContain("grayscale");
  });
});

describe("a post with no text", () => {
  /** YouTube as the catalog serves it: one kind, a video with a title in its settings. */
  function withYouTube() {
    const out = networksCatalog();
    const base = out.networks.find((n) => n.platform === "threads")!;
    out.networks.push({
      ...structuredClone(base), platform: "youtube", label: "YouTube", name: "YouTube",
      post_types: [{ ...base.post_types[0], id: "video", label: "Video", media_required: true, media_kinds: ["video", "image"], title_field: "title" }],
    });
    setNetworksCatalog(out);
  }
  afterEach(() => setNetworksCatalog(networksCatalog()));

  test("reads as its settings title, else its kind's name, in the +N more row too", () => {
    withYouTube();
    const f = card(draftItem({ socialConnectionPlatform: "youtube", contentPreview: "", title: "Launch walkthrough" }), "row");
    expect(screen.getByText("Launch walkthrough")).toBeInTheDocument();
    expect(screen.queryByText("No text")).toBeNull();
    f.unmount();
    card(draftItem({ socialConnectionPlatform: "youtube", contentPreview: "" }), "row");
    expect(screen.getByText("Video")).toBeInTheDocument();
  });

  test("a network whose kind needs no media keeps No text", () => {
    card(draftItem({ socialConnectionPlatform: "x", contentPreview: "" }), "row");
    expect(screen.getByText("No text")).toBeInTheDocument();
  });
});
