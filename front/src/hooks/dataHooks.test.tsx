/**
 * The read-side hooks that feed the notification bell and the skills list.
 *
 * Everything here is a race or a boundary: a request that must not be applied
 * after a newer one, and the one
 * retry that keeps a network blip from leaving a permanently empty list.
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { markApiNetworkFailure } from "@/services/api";
import { listSkills } from "@/services/skills";
import {
  getUnreadNotificationCount,
  listNotifications,
  listRecentNotifications,
  markNotificationsRead,
} from "@/services/notifications";
import { makeAuthValue } from "@/test/render/providers";
import { makeUser } from "@/test/factories/user";
import { deferred } from "@/test/support/deferred";
import { advance, freezeAt } from "@/test/support/time";
import { AuthContext } from "@/contexts/AuthContext";
import { NOTIFICATIONS_CHANGED_EVENT } from "@/types/notification";

import {
  markRead,
  useNotificationsList,
  useRecentNotifications,
  useUnreadNotificationCount,
} from "./useNotifications";
import { useSkills } from "./useSkills";

vi.mock("@/services/notifications", () => ({
  getUnreadNotificationCount: vi.fn(),
  listNotifications: vi.fn(),
  listRecentNotifications: vi.fn(),
  markNotificationsRead: vi.fn(),
  deleteNotifications: vi.fn(),
}));
vi.mock("@/services/skills", () => ({
  listSkills: vi.fn(),
  createSkill: vi.fn(),
  updateSkill: vi.fn(),
  deleteSkill: vi.fn(),
}));

describe("useUnreadNotificationCount", () => {
  function wrapper(user: ReturnType<typeof makeUser> | null) {
    return function Wrapper({ children }: { children: React.ReactNode }) {
      return (
        <AuthContext.Provider value={makeAuthValue({ user })}>{children}</AuthContext.Provider>
      );
    };
  }

  it("issues no request for a signed-out visitor", async () => {
    const { result } = renderHook(() => useUnreadNotificationCount(), {
      wrapper: wrapper(null),
    });

    await act(async () => {
      await Promise.resolve();
    });
    expect(getUnreadNotificationCount).not.toHaveBeenCalled();
    expect(result.current.count).toBe(0);
  });

  it("issues no request for an unverified user (the route answers 401)", async () => {
    const { result } = renderHook(() => useUnreadNotificationCount(), {
      wrapper: wrapper(makeUser({ is_email_verified: false })),
    });

    await act(async () => {
      await Promise.resolve();
    });
    expect(getUnreadNotificationCount).not.toHaveBeenCalled();
    expect(result.current.count).toBe(0);
  });

  it("shows the badge for a signed-in user", async () => {
    vi.mocked(getUnreadNotificationCount).mockResolvedValue(3);
    const { result } = renderHook(() => useUnreadNotificationCount(), {
      wrapper: wrapper(makeUser()),
    });

    await waitFor(() => expect(result.current.count).toBe(3));
  });

  it("refetches when anything in the app changes notifications", async () => {
    vi.mocked(getUnreadNotificationCount).mockResolvedValue(1);
    const { result } = renderHook(() => useUnreadNotificationCount(), {
      wrapper: wrapper(makeUser()),
    });
    await waitFor(() => expect(result.current.count).toBe(1));

    vi.mocked(getUnreadNotificationCount).mockResolvedValue(0);
    await act(async () => {
      window.dispatchEvent(new CustomEvent(NOTIFICATIONS_CHANGED_EVENT));
    });

    await waitFor(() => expect(result.current.count).toBe(0));
  });

  it("keeps the last known count when a refresh fails, and drops it on sign-out", async () => {
    vi.mocked(getUnreadNotificationCount).mockResolvedValue(3);
    let user: ReturnType<typeof makeUser> | null = makeUser();
    const { result, rerender } = renderHook(() => useUnreadNotificationCount(), {
      wrapper: ({ children }: { children: React.ReactNode }) => (
        <AuthContext.Provider value={makeAuthValue({ user })}>{children}</AuthContext.Provider>
      ),
    });
    await waitFor(() => expect(result.current.count).toBe(3));

    vi.mocked(getUnreadNotificationCount).mockRejectedValue(new Error("offline"));
    await act(async () => {
      window.dispatchEvent(new Event("focus"));
    });
    expect(getUnreadNotificationCount).toHaveBeenCalledTimes(2);
    expect(result.current.count).toBe(3);

    user = null;
    rerender();
    expect(result.current.count).toBe(0);
  });

  it("stays at zero rather than breaking the header when the first count fails", async () => {
    vi.mocked(getUnreadNotificationCount).mockRejectedValue(new Error("500"));
    const { result } = renderHook(() => useUnreadNotificationCount(), {
      wrapper: wrapper(makeUser()),
    });

    await act(async () => {
      await Promise.resolve();
    });
    expect(result.current.count).toBe(0);
  });

  it("markRead broadcasts exactly one change event", async () => {
    vi.mocked(markNotificationsRead).mockResolvedValue(undefined as never);
    const onChanged = vi.fn();
    window.addEventListener(NOTIFICATIONS_CHANGED_EVENT, onChanged);

    await markRead(["n1"]);

    expect(onChanged).toHaveBeenCalledTimes(1);
    window.removeEventListener(NOTIFICATIONS_CHANGED_EVENT, onChanged);
  });
});

describe("useRecentNotifications", () => {
  it("fetches nothing until the bell popup opens", async () => {
    vi.mocked(listRecentNotifications).mockResolvedValue([]);
    const { rerender } = renderHook(({ open }) => useRecentNotifications(open), {
      initialProps: { open: false },
    });
    expect(listRecentNotifications).not.toHaveBeenCalled();

    rerender({ open: true });
    await waitFor(() => expect(listRecentNotifications).toHaveBeenCalledTimes(1));
  });

  it("applies only the newest response when two refreshes overlap", async () => {
    // Opening and reopening the popup quickly would otherwise paint the older
    // list over the newer one.
    const first = deferred<unknown[]>();
    const second = deferred<unknown[]>();
    vi.mocked(listRecentNotifications)
      .mockReturnValueOnce(first.promise as never)
      .mockReturnValueOnce(second.promise as never);

    const { result } = renderHook(() => useRecentNotifications(true));
    act(() => result.current.refresh());

    await act(async () => {
      second.resolve([{ id: "new" }]);
      await Promise.resolve();
    });
    await act(async () => {
      first.resolve([{ id: "stale" }]);
      await Promise.resolve();
    });

    expect(result.current.items).toEqual([{ id: "new" }]);
  });
});

describe("useNotificationsList", () => {
  it("discards the previous page's response when the user pages fast", async () => {
    const page1 = deferred<unknown>();
    vi.mocked(listNotifications)
      .mockReturnValueOnce(page1.promise as never)
      .mockResolvedValue({ items: [{ id: "p2" }], total: 2 } as never);

    const { result, rerender } = renderHook(({ page }) => useNotificationsList({ page }), {
      initialProps: { page: 1 },
    });
    rerender({ page: 2 });

    await act(async () => {
      page1.resolve({ items: [{ id: "p1" }], total: 2 });
      await Promise.resolve();
    });
    await waitFor(() => expect(result.current.data).not.toBeNull());

    expect(result.current.data).toMatchObject({ items: [{ id: "p2" }] });
  });
});

describe("useSkills", () => {
  function wrapper(user: ReturnType<typeof makeUser> | null = makeUser()) {
    return function Wrapper({ children }: { children: React.ReactNode }) {
      return (
        <AuthContext.Provider value={makeAuthValue({ user })}>{children}</AuthContext.Provider>
      );
    };
  }
  let clock: ReturnType<typeof freezeAt>;
  beforeEach(() => {
    clock = freezeAt();
  });
  afterEach(() => clock.restore());

  it("retries once after a network blip so the list is not silently empty", async () => {
    // The initial load races page navigation right after login; api.ts only
    // auto-retries upstream 5xx, so this is the only cover for offline blips.
    const offline = new TypeError("Failed to fetch");
    markApiNetworkFailure(offline);
    vi.mocked(listSkills).mockRejectedValueOnce(offline);
    vi.mocked(listSkills).mockResolvedValue({ skills: [{ id: "s1" }], limit: 50 } as never);

    const { result } = renderHook(() => useSkills(), { wrapper: wrapper() });
    await act(async () => {
      await advance(0);
    });
    expect(result.current.skills).toEqual([]);

    await act(async () => {
      await advance(1500);
    });
    expect(result.current.skills).toHaveLength(1);
  });

  it("does not retry a server error — that is the API client's job", async () => {
    // The hook reports this one to product analytics via console.error; silence it so the
    // expected failure does not read as a broken test.
    vi.spyOn(console, "error").mockImplementation(() => {});
    vi.mocked(listSkills).mockRejectedValue(new Error("500 Internal Server Error"));

    renderHook(() => useSkills(), { wrapper: wrapper() });
    await act(async () => {
      await advance(5000);
    });

    expect(listSkills).toHaveBeenCalledTimes(1);
  });

  it("asks nothing for an unverified user and stops loading (the route answers 401)", async () => {
    const { result } = renderHook(() => useSkills(), {
      wrapper: wrapper(makeUser({ is_email_verified: false })),
    });
    await act(async () => {
      await advance(0);
    });

    expect(listSkills).not.toHaveBeenCalled();
    expect(result.current.isLoading).toBe(false);
    expect(result.current.skills).toEqual([]);
  });

  it("cancels the pending retry when the page unmounts first", async () => {
    const offline = new TypeError("Failed to fetch");
    markApiNetworkFailure(offline);
    vi.mocked(listSkills).mockRejectedValue(offline);

    const { unmount } = renderHook(() => useSkills(), { wrapper: wrapper() });
    await act(async () => {
      await advance(0);
    });
    unmount();

    await act(async () => {
      await advance(5000);
    });
    expect(listSkills).toHaveBeenCalledTimes(1);
  });
});
