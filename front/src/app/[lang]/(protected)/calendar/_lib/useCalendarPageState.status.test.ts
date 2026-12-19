/**
 * The status filter of both modes (All · Drafts · Scheduled · Published · Failed ·
 * Archive; the List's tab is the Calendar's filter): kept in
 * `?status=` and remembered like the view (the Archive never), and an older
 * build's "Show drafts" choice retired on the first visit.
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { seedStorage } from "@/test/fakes/storage";
import { setSearchParams } from "@/test/setup";
import { STORAGE_KEYS } from "@/lib/storageKeys";

import { useCalendarPageState } from "./useCalendarPageState";

const STATUS_KEY = STORAGE_KEYS.calendarStatusFilter;
const OLD_KEY = STORAGE_KEYS.calendarShowDrafts;

async function renderState() {
  const view = renderHook(() => useCalendarPageState());
  await waitFor(() => expect(view.result.current.connectorsLoading).toBe(false), { timeout: 10_000 });
  return view;
}

describe("useCalendarPageState — the status filter", () => {
  it("opens All on a first visit", async () => {
    const { result } = await renderState();
    expect(result.current.statusFilter).toBe("all");
  });

  it("opens an older build's Show drafts off as All, and retires its key", async () => {
    seedStorage({ [OLD_KEY]: "0" });
    const { result } = await renderState();
    expect(result.current.statusFilter).toBe("all");
    expect(localStorage.getItem(OLD_KEY)).toBeNull();
  });

  it("restores the remembered filter when the URL has no ?status=", async () => {
    seedStorage({ [STATUS_KEY]: "failed" });
    const { result } = await renderState();
    expect(result.current.statusFilter).toBe("failed");
  });

  it("lets ?status= win over the remembered filter, and remembers it (an old `posted` as Published)", async () => {
    seedStorage({ [STATUS_KEY]: "drafts" });
    setSearchParams({ view: "week", status: "posted" });
    const { result } = await renderState();
    expect(result.current.statusFilter).toBe("published");
    await waitFor(() => expect(localStorage.getItem(STATUS_KEY)).toBe("published"));
  });

  it("keeps the Archive across Calendar ↔ List, and never remembers it for a later visit", async () => {
    setSearchParams({ view: "week", status: "failed" });
    const view = await renderState();
    expect(view.result.current.statusFilter).toBe("failed");
    act(() => setSearchParams({ view: "list", status: "archived" }));
    view.rerender();
    expect(view.result.current.mode).toBe("list");
    expect(view.result.current.statusFilter).toBe("archived");
    const pushState = vi.spyOn(window.history, "pushState").mockImplementation(() => {});
    act(() => view.result.current.setView("week"));
    expect(String(pushState.mock.calls.at(-1)?.[2])).toContain("status=archived");
    pushState.mockRestore();
    // A pick of it in the Calendar is no memory either.
    act(() => setSearchParams({ view: "week", status: "archived" }));
    view.rerender();
    act(() => view.result.current.setStatusFilter("archived"));
    act(() => view.result.current.rememberStatusFilter("archived"));
    expect(localStorage.getItem(STATUS_KEY)).toBe("failed");
    // A visit with no ?status= opens the last other pick.
    act(() => setSearchParams({ view: "week" }));
    view.rerender();
    expect(view.result.current.statusFilter).toBe("failed");
  });

  it("never opens a paramless visit on an Archive stored by an older build", async () => {
    seedStorage({ [STATUS_KEY]: "archived" });
    const { result } = await renderState();
    expect(result.current.statusFilter).toBe("all");
  });

  it("ignores a ?status= it does not know", async () => {
    setSearchParams({ view: "week", status: "bogus" });
    const { result } = await renderState();
    expect(result.current.statusFilter).toBe("all");
  });

  it("reads the List's tab as the shared status: Drafts in the List opens the Calendar on Drafts", async () => {
    seedStorage({ [STATUS_KEY]: "failed" });
    setSearchParams({ view: "list", status: "draft" });
    const view = await renderState();
    expect(view.result.current.mode).toBe("list");
    expect(view.result.current.statusFilter).toBe("drafts");
    await waitFor(() => expect(localStorage.getItem(STATUS_KEY)).toBe("drafts"));
    const pushState = vi.spyOn(window.history, "pushState").mockImplementation(() => {});
    act(() => view.result.current.setMode("calendar"));
    expect(String(pushState.mock.calls.at(-1)?.[2])).toContain("status=drafts");
    pushState.mockRestore();
  });

  it("remembers a List tab pick without writing the address", async () => {
    const replaceState = vi.spyOn(window.history, "replaceState").mockImplementation(() => {});
    setSearchParams({ view: "list" });
    const { result } = await renderState();
    const calls = replaceState.mock.calls.length;
    act(() => result.current.rememberStatusFilter("scheduled"));
    expect(result.current.statusFilter).toBe("scheduled");
    expect(localStorage.getItem(STATUS_KEY)).toBe("scheduled");
    expect(replaceState.mock.calls.length).toBe(calls);
    replaceState.mockRestore();
  });

  it("writes a pick to the URL and storage; All clears both", async () => {
    const replaceState = vi.spyOn(window.history, "replaceState").mockImplementation(() => {});
    setSearchParams({ view: "week" });
    const { result } = await renderState();

    act(() => result.current.setStatusFilter("failed"));
    expect(result.current.statusFilter).toBe("failed");
    expect(localStorage.getItem(STATUS_KEY)).toBe("failed");
    expect(String(replaceState.mock.calls.at(-1)?.[2])).toContain("status=failed");

    act(() => result.current.setStatusFilter("all"));
    expect(result.current.statusFilter).toBe("all");
    expect(localStorage.getItem(STATUS_KEY)).toBeNull();
    expect(String(replaceState.mock.calls.at(-1)?.[2])).not.toContain("status=");
    replaceState.mockRestore();
  });

  it("goes back to All from Drafts: the URL's old ?status= never wins back", async () => {
    const replaceState = vi.spyOn(window.history, "replaceState").mockImplementation(() => {});
    setSearchParams({ view: "week", status: "drafts" });
    const view = await renderState();
    expect(view.result.current.statusFilter).toBe("drafts");

    // The pick renders once while the router still reads ?status=drafts, then the URL drops it.
    act(() => view.result.current.setStatusFilter("all"));
    act(() => setSearchParams({ view: "week" }));
    view.rerender();
    expect(view.result.current.statusFilter).toBe("all");
    expect(localStorage.getItem(STATUS_KEY)).toBeNull();

    // A new link's ?status= still wins.
    act(() => setSearchParams({ view: "week", status: "failed" }));
    view.rerender();
    expect(view.result.current.statusFilter).toBe("failed");
    replaceState.mockRestore();
  });

  it("carries the filter into every view's URL, the list's too", async () => {
    seedStorage({ [STATUS_KEY]: "scheduled" });
    setSearchParams({ view: "week", status: "scheduled" });
    const pushState = vi.spyOn(window.history, "pushState").mockImplementation(() => {});
    const { result } = await renderState();
    act(() => result.current.setView("month"));
    expect(String(pushState.mock.calls.at(-1)?.[2])).toContain("status=scheduled");
    act(() => result.current.setView("posts"));
    expect(String(pushState.mock.calls.at(-1)?.[2])).toContain("status=scheduled");
    pushState.mockRestore();
  });
});
