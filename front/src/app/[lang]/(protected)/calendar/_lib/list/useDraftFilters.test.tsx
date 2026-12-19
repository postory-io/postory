/**
 * The list's tab and URL rules: every in-page URL update goes through the one
 * builder (`postsListUrl`), so the list never writes a `/drafts` address again,
 * and old links land on a real tab. All is the default, with no status in the URL.
 * The tab is the calendar's status (one vocabulary, one memory ):
 * a status-less list opens the status the page remembers (`useCalendarPageState`).
 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { setSearchParams } from "@/test/setup";
import { listQueryOf, listTabOf, useDraftFilters } from "./useDraftFilters";

const filter = {
  connectors: [],
  filterConnectionId: null,
  onSelectConnection: vi.fn(),
  labelIds: [],
  setLabelIds: vi.fn(),
  statusFilter: "all" as const,
  rememberStatusFilter: vi.fn(),
};
afterEach(() => vi.restoreAllMocks());

describe("useDraftFilters", () => {
  it("opens All when the URL names no tab and nothing is remembered", () => {
    setSearchParams({ view: "list" });
    const { result } = renderHook(() => useDraftFilters(filter));
    expect(result.current.statusParam).toBe("all");
  });

  it("keeps a link's own tab, and reads an old ?status=draft as Drafts, rewriting the address", () => {
    const replaceState = vi.spyOn(window.history, "replaceState").mockImplementation(() => {});
    setSearchParams({ view: "list", status: "failed" });
    expect(renderHook(() => useDraftFilters(filter)).result.current.statusParam).toBe("failed");

    setSearchParams({ view: "list", status: "draft", focus: "p1" });
    const { result } = renderHook(() => useDraftFilters(filter));
    expect(result.current.statusParam).toBe("drafts");
    expect(replaceState).toHaveBeenCalledWith(null, "", "/calendar?view=list&status=drafts&focus=p1");
  });

  it("reads an old ?view=history link as the Published tab", () => {
    setSearchParams({ view: "history" });
    const { result } = renderHook(() => useDraftFilters(filter));
    expect(result.current.statusParam).toBe("published");
    expect(result.current.isPublished).toBe(true);
  });

  it("lands a malformed status on All (no status), keeping the deep-link params, at the list's address", () => {
    const replaceState = vi.spyOn(window.history, "replaceState").mockImplementation(() => {});
    setSearchParams({ view: "list", status: "ready", focus: "p1" });
    const { result } = renderHook(() => useDraftFilters(filter));
    expect(result.current.statusParam).toBe("all");
    expect(replaceState).toHaveBeenCalledWith(null, "", "/calendar?view=list&focus=p1");
  });

  // The Archive is handed on like any pick: the page state keeps it out of the memory
  // (`useCalendarPageState.status.test.ts`).
  it("switches tab natively, keeps the search, and hands every pick to the shared memory", () => {
    const pushState = vi.spyOn(window.history, "pushState").mockImplementation(() => {});
    const rememberStatusFilter = vi.fn();
    setSearchParams({ view: "list", q: "launch" });
    const { result } = renderHook(() => useDraftFilters({ ...filter, rememberStatusFilter }));
    act(() => result.current.handleTabChange("published"));
    expect(pushState).toHaveBeenCalledWith(null, "", "/calendar?view=list&status=published&q=launch");
    expect(rememberStatusFilter).toHaveBeenLastCalledWith("published");
    act(() => result.current.handleTabChange("archived"));
    expect(pushState).toHaveBeenLastCalledWith(null, "", "/calendar?view=list&status=archived&q=launch");
    expect(rememberStatusFilter).toHaveBeenLastCalledWith("archived");
    act(() => result.current.handleTabChange("all"));
    expect(pushState).toHaveBeenLastCalledWith(null, "", "/calendar?view=list&q=launch");
    expect(rememberStatusFilter).toHaveBeenLastCalledWith("all");
  });

  it("retains selected tags on a tab change and clears them with the other filters", () => {
    const push = vi.spyOn(window.history, "pushState").mockImplementation(() => {});
    const setLabelIds = vi.fn();
    setSearchParams({ view: "list", labels: "a,b" });
    const { result } = renderHook(() => useDraftFilters({ ...filter, labelIds: ["a", "b"], setLabelIds }));
    expect(result.current.hasActiveFilter).toBe(true);
    act(() => result.current.handleTabChange("drafts"));
    expect(push).toHaveBeenCalledWith(null, "", "/calendar?view=list&status=drafts&labels=a%2Cb");
    act(() => result.current.clearAllFilters());
    expect(setLabelIds).toHaveBeenCalledWith([]);
  });

  it("clears the shared account filter with the rest", () => {
    vi.spyOn(window.history, "replaceState").mockImplementation(() => {});
    const onSelectConnection = vi.fn();
    setSearchParams({ view: "list", q: "launch" });
    const { result } = renderHook(() =>
      useDraftFilters({ ...filter, filterConnectionId: "conn-a", onSelectConnection }),
    );
    expect(result.current.hasActiveFilter).toBe(true);
    act(() => result.current.clearAllFilters());
    expect(onSelectConnection).toHaveBeenCalledWith(null);
  });

  it("opens a status-less list on the remembered status and writes it into the address", () => {
    const replaceState = vi.spyOn(window.history, "replaceState").mockImplementation(() => {});
    setSearchParams({ view: "list" });
    const { result } = renderHook(() => useDraftFilters({ ...filter, statusFilter: "drafts" }));
    expect(result.current.statusParam).toBe("drafts");
    expect(replaceState).toHaveBeenCalledWith(null, "", "/calendar?view=list&status=drafts");
  });

  it("a date range on Scheduled is an active filter (the toolbar is the same on every tab)", () => {
    setSearchParams({ view: "list", status: "scheduled" });
    const { result } = renderHook(() => useDraftFilters(filter));
    act(() => result.current.setDateRange("2026-11-01", "2026-11-30"));
    expect(result.current.hasActiveFilter).toBe(true);
  });
});

describe("listQueryOf / listTabOf", () => {
  it("asks the posts list for each tab in its own statuses", () => {
    expect(listQueryOf("drafts")).toEqual({ status: "draft" });
    expect(listQueryOf("scheduled")).toEqual({ status: "scheduled", delivery: "waiting" });
    expect(listQueryOf("failed")).toEqual({ status: "scheduled", delivery: "failed" });
    expect(listQueryOf("published")).toEqual({ status: "published" });
    expect(listQueryOf("archived")).toEqual({ status: "archived" });
    expect(listTabOf("draft")).toBe("drafts");
    expect(listTabOf("scheduled")).toBe("scheduled");
  });
});
