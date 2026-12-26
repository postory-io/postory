/**
 * The project rail's list. `/api/studio/projects`
 * needs a verified email, so an unverified account asks nothing — its rail is
 * empty, not an error whose "Try again" could never work — and the list loads
 * once the refreshed user comes back verified.
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AuthContext } from "@/contexts/AuthContext";
import { ApiError } from "@/services/apiError";
import { deleteStudioProject, listStudioProjects, renameStudioProject } from "@/services/studio";
import { makeUser } from "@/test/factories/user";
import { makeAuthValue } from "@/test/render/providers";
import type { UserResponse } from "@/types/auth";
import type { StudioProjectSummary } from "@/types/studio";

import { useChatRenames, useStudioProjects } from "./useStudioProjects";

vi.mock("@/services/studio", () => ({
  listStudioProjects: vi.fn(),
  deleteStudioProject: vi.fn(),
  renameStudioProject: vi.fn(),
}));

const list = vi.mocked(listStudioProjects);

function withUser(user: UserResponse) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <AuthContext.Provider value={makeAuthValue({ user })}>{children}</AuthContext.Provider>;
  };
}

beforeEach(() => {
  list.mockReset();
});

describe("useStudioProjects", () => {
  it.each(["posts"] as const)(
    "an unverified account asks nothing and shows an empty %s rail",
    async () => {
      const { result } = renderHook(() => useStudioProjects(""), {
        wrapper: withUser(makeUser({ is_email_verified: false })),
      });

      await waitFor(() => expect(result.current.isLoading).toBe(false));
      expect(list).not.toHaveBeenCalled();
      expect(result.current.error).toBe(false);
      expect(result.current.projects).toEqual([]);
      expect(result.current.hasMore).toBe(false);
    },
  );

  it("loads once the user is verified", async () => {
    list.mockResolvedValue({ projects: [], nextCursor: null, hasMore: false });
    const { result } = renderHook(() => useStudioProjects(""), {
      wrapper: withUser(makeUser()),
    });

    await waitFor(() => expect(list).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.error).toBe(false);
  });

  it("reports a failure as an error", async () => {
    list.mockImplementation(async () => {
      throw new ApiError(500, "boom");
    });
    const { result } = renderHook(() => useStudioProjects(""), {
      wrapper: withUser(makeUser()),
    });

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.error).toBe(true);
  });

  it("takes a delete answered 404 (already gone: an earlier, late delete) as deleted, and rethrows any other failure", async () => {
    const row = { id: "p1", kind: "ai", title: "x" } as never;
    list.mockResolvedValue({ projects: [row], nextCursor: null, hasMore: false });
    const { result } = renderHook(() => useStudioProjects(""), { wrapper: withUser(makeUser()) });
    await waitFor(() => expect(result.current.projects).toHaveLength(1));

    vi.mocked(deleteStudioProject).mockRejectedValueOnce(new ApiError(500, "boom"));
    await expect(result.current.remove("ai", "p1")).rejects.toBeInstanceOf(ApiError);
    expect(result.current.projects).toHaveLength(1);

    vi.mocked(deleteStudioProject).mockRejectedValueOnce(new ApiError(404, "Session not found"));
    await act(async () => { await result.current.remove("ai", "p1"); });
    expect(result.current.projects).toHaveLength(0);
  });

  it("says a rename to the open chat, and only one the server took", async () => {
    list.mockResolvedValue({ projects: [{ id: "p1", kind: "ai", title: "Old" } as never], nextCursor: null, hasMore: false });
    const heard = vi.fn();
    const { result } = renderHook(() => { useChatRenames(heard); return useStudioProjects(""); }, { wrapper: withUser(makeUser()) });
    await waitFor(() => expect(result.current.projects).toHaveLength(1));

    vi.mocked(renameStudioProject).mockRejectedValueOnce(new ApiError(500, "boom"));
    await expect(result.current.rename("ai", "p1", "New")).rejects.toBeInstanceOf(ApiError);
    expect(heard).not.toHaveBeenCalled();

    vi.mocked(renameStudioProject).mockResolvedValueOnce(undefined as never);
    await act(async () => { await result.current.rename("ai", "p1", "New"); });
    expect(heard).toHaveBeenCalledExactlyOnceWith({ sessionId: "p1", title: "New" });
  });

  it("refreshes durable activity and keeps loaded pages and rows across a temporary backend outage", async () => {
    vi.useFakeTimers();
    const project = (id: string, activityState: StudioProjectSummary["activityState"] = "idle"): StudioProjectSummary => ({
      id, kind: "ai", title: id, preview: null, accounts: [], activityState,
      createdAt: "2026-12-04T00:00:00Z", updatedAt: "2026-12-04T00:00:00Z",
    });
    try {
      list.mockResolvedValueOnce({ projects: [project("a")], nextCursor: "older", hasMore: true });
      const { result, unmount } = renderHook(() => useStudioProjects(""), { wrapper: withUser(makeUser()) });
      await act(async () => { await vi.advanceTimersByTimeAsync(251); });
      list.mockResolvedValueOnce({ projects: [project("b")], nextCursor: null, hasMore: false });
      await act(async () => { await result.current.loadMore(); });
      expect(result.current.projects.map(p => p.id)).toEqual(["a", "b"]);

      list.mockResolvedValueOnce({ projects: [project("a", "processing"), project("b", "processing")], nextCursor: null, hasMore: false });
      await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
      expect(result.current.isLoading).toBe(false);
      expect(result.current.projects.map(p => p.activityState)).toEqual(["processing", "processing"]);

      list.mockRejectedValueOnce(new ApiError(503, "restarting"));
      await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
      expect(result.current.projects.map(p => p.id)).toEqual(["a", "b"]);
      expect(result.current.error).toBe(false);

      list.mockResolvedValueOnce({ projects: [project("a"), project("b")], nextCursor: null, hasMore: false });
      await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
      expect(result.current.projects.map(p => p.activityState)).toEqual(["idle", "idle"]);
      unmount();
      const calls = list.mock.calls.length;
      await vi.advanceTimersByTimeAsync(5000);
      expect(list).toHaveBeenCalledTimes(calls);
    } finally {
      vi.useRealTimers();
    }
  });

  it("asks nothing while the tab is hidden, once as it comes back, and keeps equal rows as they are", async () => {
    vi.useFakeTimers();
    let visibility: DocumentVisibilityState = "visible";
    const seen = vi.spyOn(document, "visibilityState", "get").mockImplementation(() => visibility);
    const show = (state: DocumentVisibilityState) => { visibility = state; document.dispatchEvent(new Event("visibilitychange")); };
    const page = (title: string) => ({ projects: [{ id: "a", kind: "ai", title } as never], nextCursor: null, hasMore: false });
    try {
      list.mockImplementation(async () => page("Chat"));
      const { result, unmount } = renderHook(() => useStudioProjects(""), { wrapper: withUser(makeUser()) });
      await act(async () => { await vi.advanceTimersByTimeAsync(251); });
      const { projects, refetch } = result.current;
      expect(projects).toHaveLength(1);

      const calls = list.mock.calls.length;
      await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
      expect(list).toHaveBeenCalledTimes(calls + 1);
      expect(result.current.projects).toBe(projects);
      expect(result.current.refetch).toBe(refetch);

      show("hidden");
      await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
      expect(list).toHaveBeenCalledTimes(calls + 1);

      list.mockImplementation(async () => page("Renamed"));
      await act(async () => { show("visible"); await vi.advanceTimersByTimeAsync(0); });
      expect(list).toHaveBeenCalledTimes(calls + 2);
      expect(result.current.projects[0].title).toBe("Renamed");
      unmount();
    } finally {
      seen.mockRestore();
      vi.useRealTimers();
    }
  });
});
