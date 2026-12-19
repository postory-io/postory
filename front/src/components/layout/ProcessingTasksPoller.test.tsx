/**
 * GET /api/sessions/active-task needs a verified email. The poller ran for any
 * signed-in user, so an unverified one got a 401 every four seconds.
 */
import { act, render, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AuthContext } from "@/contexts/AuthContext";
import { ProcessingSessionProvider } from "@/contexts/ProcessingSessionContext";
import { getUserActiveTasks } from "@/services/sessions";
import { CREDITS_SPENT_EVENT } from "@/services/usage";
import { makeUser } from "@/test/factories/user";
import { makeAuthValue } from "@/test/render/providers";

import { ProcessingTasksPoller } from "./ProcessingTasksPoller";

vi.mock("@/services/sessions", () => ({
  getUserActiveTasks: vi.fn(async () => ({ sessions: [], limit: 3 })),
}));

function Harness({ verified }: { verified: boolean }) {
  return (
    <AuthContext.Provider value={makeAuthValue({ user: makeUser({ is_email_verified: verified }) })}>
      <ProcessingSessionProvider>
        <ProcessingTasksPoller />
      </ProcessingSessionProvider>
    </AuthContext.Provider>
  );
}

beforeEach(() => {
  vi.mocked(getUserActiveTasks).mockClear();
});

describe("ProcessingTasksPoller", () => {
  it("makes no active-task request for an unverified user", async () => {
    vi.useFakeTimers();
    try {
      render(<Harness verified={false} />);
      await vi.advanceTimersByTimeAsync(12_000);
      expect(getUserActiveTasks).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("starts polling once the user is verified", async () => {
    const { rerender } = render(<Harness verified={false} />);
    expect(getUserActiveTasks).not.toHaveBeenCalled();

    rerender(<Harness verified />);

    await waitFor(() => expect(getUserActiveTasks).toHaveBeenCalledTimes(1));
  });

  it("refetches the credit balance when a task leaves the active list", async () => {
    let spent = 0;
    const onSpent = () => { spent++; };
    window.addEventListener(CREDITS_SPENT_EVENT, onSpent);
    vi.useFakeTimers();
    try {
      const running = { sessions: [{ sessionId: "s-1", taskId: "t-1" }], limit: 3 };
      // Running for two polls, then the default mock: no task left.
      vi.mocked(getUserActiveTasks).mockResolvedValueOnce(running).mockResolvedValueOnce(running);
      render(<Harness verified />);
      await act(() => vi.advanceTimersByTimeAsync(4_000));
      expect(getUserActiveTasks).toHaveBeenCalledTimes(2);
      expect(spent).toBe(0);

      await act(() => vi.advanceTimersByTimeAsync(4_000));
      expect(getUserActiveTasks).toHaveBeenCalledTimes(3);
      expect(spent).toBe(1);
    } finally {
      vi.useRealTimers();
      window.removeEventListener(CREDITS_SPENT_EVENT, onSpent);
    }
  });
});
