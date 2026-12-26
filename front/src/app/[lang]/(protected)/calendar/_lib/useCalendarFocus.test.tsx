/**
 * The calendar's half of the `?focus=` link: the chat card's
 * status opens /calendar?focus=<id>; a calendar view steps to the post's day,
 * drops a filter that hides it, blinks its card once drawn, and takes the
 * param off the address.
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setSearchParams } from "@/test/setup";
import { IntlWrapper } from "@/test/render/providers";
import { makePost } from "@/test/factories";
import { getPost } from "@/services/posts";
import { listPostRows } from "@/services/scheduled-posts";
import { ApiError } from "@/services/api";
import type { ScheduledPost } from "@/types/scheduled-post";
import { useCalendarFocus } from "./useCalendarFocus";

vi.mock("@/services/posts", () => ({ getPost: vi.fn() }));
vi.mock("@/services/scheduled-posts", () => ({ listPostRows: vi.fn(async () => []) }));
vi.mock("sonner", () => ({ toast: Object.assign(vi.fn(), { error: vi.fn() }) }));

function inputs(over: Record<string, unknown> = {}) {
  return {
    statusFilter: "all" as const,
    setStatusFilter: vi.fn(),
    filterConnectionId: null,
    handleSelectConnector: vi.fn(),
    labelIds: [] as string[],
    setLabelIds: vi.fn(),
    setCurrentDate: vi.fn(),
    ...over,
  };
}

/** A card of the post as the grid draws it, on its day. */
function drawCard(postId: string, date: string) {
  const grid = document.createElement("section");
  grid.setAttribute("data-calendar-grid", "");
  const card = document.createElement("div");
  card.setAttribute("data-card-post-id", postId);
  card.setAttribute("data-date", date);
  card.scrollIntoView = vi.fn();
  grid.appendChild(card);
  document.body.appendChild(grid);
  return card;
}

beforeEach(() => {
  window.history.replaceState(null, "", "/calendar?view=week&focus=p1");
  vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => { cb(0); return 0; });
  const css = (globalThis as { CSS?: { escape?: (v: string) => string } }).CSS ?? {};
  css.escape ??= (v) => v;
  (globalThis as { CSS?: unknown }).CSS = css;
});
afterEach(() => {
  document.body.innerHTML = "";
  vi.restoreAllMocks();
  vi.mocked(getPost).mockReset();
});

describe("useCalendarFocus", () => {
  it("steps to a scheduled post's delivery day, scrolls its card into view, blinks it and strips the param", async () => {
    setSearchParams({ view: "week", focus: "p1" });
    vi.mocked(getPost).mockResolvedValue(makePost({ id: "p1", status: "scheduled" }));
    const at = new Date(2026, 11, 5, 10, 0);
    vi.mocked(listPostRows).mockResolvedValue([
      { id: "r1", postId: "p1", socialConnectionId: "conn-a", scheduledAt: at.toISOString(), status: "pending" } as ScheduledPost,
    ]);
    const card = drawCard("p1", "2026-12-05");
    const input = inputs({ statusFilter: "drafts" });
    const { result } = renderHook(() => useCalendarFocus(input), { wrapper: IntlWrapper });
    await waitFor(() => expect(result.current).toBe("p1"));
    expect(input.setCurrentDate).toHaveBeenCalledWith(at);
    // The Drafts filter would hide it: All.
    expect(input.setStatusFilter).toHaveBeenCalledWith("all");
    expect(card.scrollIntoView).toHaveBeenCalled();
    expect(window.location.search).toBe("?view=week");
  });

  it("puts a draft at its event date and drops the channel and tag filters that hide it", async () => {
    setSearchParams({ view: "month", focus: "p1" });
    const eventDate = new Date(2026, 11, 3, 9, 0);
    vi.mocked(getPost).mockResolvedValue(makePost({ id: "p1", status: "draft", eventDate: eventDate.toISOString(), socialConnectionId: "conn-a" }));
    drawCard("p1", "2026-12-03");
    const input = inputs({ statusFilter: "drafts", filterConnectionId: "conn-b", labelIds: ["l1"] });
    const { result } = renderHook(() => useCalendarFocus(input), { wrapper: IntlWrapper });
    await waitFor(() => expect(result.current).toBe("p1"));
    expect(input.setCurrentDate).toHaveBeenCalledWith(eventDate);
    expect(listPostRows).not.toHaveBeenCalled();
    expect(input.setStatusFilter).not.toHaveBeenCalled();
    expect(input.handleSelectConnector).toHaveBeenCalledWith(null);
    expect(input.setLabelIds).toHaveBeenCalledWith([]);
  });

  it("a post that is gone says so and leaves the view as it was", async () => {
    setSearchParams({ view: "week", focus: "p1" });
    vi.mocked(getPost).mockRejectedValue(new ApiError(404, "Not found"));
    const { toast } = await import("sonner");
    const input = inputs();
    renderHook(() => useCalendarFocus(input), { wrapper: IntlWrapper });
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("That post no longer exists"));
    expect(input.setCurrentDate).not.toHaveBeenCalled();
    expect(window.location.search).toBe("?view=week");
  });

  it("opens a full day's \"+N more\" that holds the post and blinks its card there", async () => {
    setSearchParams({ view: "month", focus: "p1" });
    const eventDate = new Date(2026, 11, 3, 9, 0);
    vi.mocked(getPost).mockResolvedValue(makePost({ id: "p1", status: "draft", eventDate: eventDate.toISOString() }));
    const grid = document.createElement("section");
    grid.setAttribute("data-calendar-grid", "");
    const more = document.createElement("button");
    more.setAttribute("data-testid", "calendar-more-posts");
    more.setAttribute("data-date", "2026-12-03");
    more.setAttribute("data-post-ids", "p0 p1 p2");
    let card: HTMLElement | null = null;
    // Its click draws the popover (portalled outside the grid), the post's card in it.
    more.addEventListener("click", () => {
      const popover = document.createElement("div");
      popover.setAttribute("data-testid", "calendar-more-posts-popover");
      card = document.createElement("div");
      card.setAttribute("data-card-post-id", "p1");
      card.setAttribute("data-date", "2026-12-03");
      card.scrollIntoView = vi.fn();
      popover.appendChild(card);
      document.body.appendChild(popover);
    });
    grid.appendChild(more);
    document.body.appendChild(grid);
    const { result } = renderHook(() => useCalendarFocus(inputs()), { wrapper: IntlWrapper });
    await waitFor(() => expect(result.current).toBe("p1"));
    expect(card!.scrollIntoView).toHaveBeenCalled();
    expect(document.querySelectorAll("[data-testid=calendar-more-posts-popover]")).toHaveLength(1);
    expect(window.location.search).toBe("?view=week");
  });

  it("a read that fails for another reason keeps the link, says so, and Retry reads it again", async () => {
    setSearchParams({ view: "week", focus: "p1" });
    vi.mocked(getPost).mockRejectedValueOnce(new ApiError(503, "Unavailable"));
    const { toast } = await import("sonner");
    vi.mocked(toast.error).mockClear();
    const input = inputs();
    const { result } = renderHook(() => useCalendarFocus(input), { wrapper: IntlWrapper });
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Couldn't open that post", expect.objectContaining({
      action: expect.objectContaining({ label: "Retry" }),
    })));
    expect(window.location.search).toBe("?view=week&focus=p1");
    expect(input.setCurrentDate).not.toHaveBeenCalled();

    const eventDate = new Date(2026, 11, 3, 9, 0);
    vi.mocked(getPost).mockResolvedValue(makePost({ id: "p1", status: "draft", eventDate: eventDate.toISOString() }));
    drawCard("p1", "2026-12-03");
    const action = vi.mocked(toast.error).mock.calls[0][1]?.action as unknown as { onClick: () => void };
    act(() => action.onClick());
    await waitFor(() => expect(result.current).toBe("p1"));
    expect(input.setCurrentDate).toHaveBeenCalledWith(eventDate);
    expect(window.location.search).toBe("?view=week");
  });

  it.each(["onAutoClose", "onDismiss"] as const)("the failed read's toast closed with no Retry (%s) drops the link, so a second click reads it again", async (closed) => {
    setSearchParams({ view: "week", focus: "p1" });
    vi.mocked(getPost).mockRejectedValue(new ApiError(503, "Unavailable"));
    const { toast } = await import("sonner");
    vi.mocked(toast.error).mockClear();
    const input = inputs();
    const { rerender } = renderHook(() => useCalendarFocus(input), { wrapper: IntlWrapper });
    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
    expect(window.location.search).toBe("?view=week&focus=p1");
    vi.mocked(toast.error).mock.calls[0][1]?.[closed]?.({ id: "t" });
    expect(window.location.search).toBe("?view=week");

    setSearchParams({ view: "week" });
    rerender();
    setSearchParams({ view: "week", focus: "p1" });
    rerender();
    await waitFor(() => expect(getPost).toHaveBeenCalledTimes(2));
  });

  it("stops the blink after a moment", async () => {
    // The blink's 3 s end when the test says; every other timer runs as it is.
    const real = globalThis.setTimeout;
    let threeSecondsPass: (() => void) | undefined;
    vi.spyOn(globalThis, "setTimeout").mockImplementation(((run: () => void, ms?: number) => {
      if (ms !== 3000) return real(run, ms);
      threeSecondsPass = run;
      return 0;
    }) as typeof setTimeout);
    setSearchParams({ view: "week", focus: "p1" });
    const eventDate = new Date(2026, 11, 3, 9, 0);
    vi.mocked(getPost).mockResolvedValue(makePost({ id: "p1", status: "draft", eventDate: eventDate.toISOString() }));
    drawCard("p1", "2026-12-03");
    const { result } = renderHook(() => useCalendarFocus(inputs()), { wrapper: IntlWrapper });
    await waitFor(() => expect(result.current).toBe("p1"));
    act(() => threeSecondsPass?.());
    expect(result.current).toBeNull();
  });
});
