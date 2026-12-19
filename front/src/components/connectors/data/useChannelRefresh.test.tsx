/**
 * One channel's "Refresh now": the hour's cache answers with
 * nothing run and nothing charged; a new run is followed to its end and says
 * what it took; a refusal becomes a problem the bar can name, never a throw.
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/services/api";
import type { AccountDataRefreshResponse } from "@/types/accountData";

import { fakeAccountDataApi, makeRun } from "./accountDataFixtures";
import { useChannelRefresh } from "./useChannelRefresh";

const gate = vi.hoisted(() => ({ refreshUsage: vi.fn(), trackSettlement: vi.fn(), creditBalance: 50 }));
vi.mock("@/contexts/CalendarGateContext", () => ({ useOptionalCalendarGate: () => gate }));

function response(over: Partial<AccountDataRefreshResponse> = {}): AccountDataRefreshResponse {
  const run = makeRun({ id: "r1", kind: "refresh", status: "pending", credit_budget: 1, credits_charged: 0 });
  return {
    run_id: "r1", status: "pending", cached: false, joined: false, refreshed_at: null,
    next_free_at: null, credits_charged: 0,
    run: run as unknown as AccountDataRefreshResponse["run"],
    ...over,
  };
}

afterEach(() => {
  gate.refreshUsage.mockReset();
  gate.trackSettlement.mockReset();
  vi.useRealTimers();
});

describe("useChannelRefresh", () => {
  it("follows a new run to its end and says what it took", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const refresh = vi.fn().mockResolvedValue(response());
    const getRun = vi
      .fn()
      .mockResolvedValueOnce(makeRun({ id: "r1", kind: "refresh", status: "running" }))
      .mockResolvedValueOnce(makeRun({ id: "r1", kind: "refresh", status: "completed", credits_charged: 1 }));
    const onFinished = vi.fn();
    const { result } = renderHook(() =>
      useChannelRefresh({ connectionId: "c1", trigger: "analytics", onFinished, api: fakeAccountDataApi({ refresh, getRun }) }),
    );
    await act(() => result.current.start());
    expect(result.current.running).toBe(true);
    // A new run holds its credit until it settles: the balance on screen follows it.
    expect(gate.trackSettlement).toHaveBeenCalledWith("c1", "r1");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3200);
    });
    await waitFor(() => expect(result.current.running).toBe(false));
    expect(getRun).toHaveBeenCalledTimes(2);
    expect(result.current.lastCharged).toBe(1);
    expect(result.current.problem).toBeNull();
    expect(refresh).toHaveBeenCalledWith(
      "c1",
      expect.objectContaining({ trigger: "analytics", idempotency_key: expect.any(String) }),
    );
    expect(onFinished).toHaveBeenCalledWith({ run: expect.objectContaining({ id: "r1", status: "completed" }) });
    expect(gate.refreshUsage).toHaveBeenCalled();
  });

  it("joins a refresh already running without tracking a second hold", async () => {
    const refresh = vi.fn().mockResolvedValue(
      response({ joined: true, status: "completed", run: makeRun({ id: "r1", kind: "refresh", status: "completed", credits_charged: 1 }) as unknown as AccountDataRefreshResponse["run"] }),
    );
    const { result } = renderHook(() =>
      useChannelRefresh({ connectionId: "c1", trigger: "user", api: fakeAccountDataApi({ refresh }) }),
    );
    await act(() => result.current.start());
    expect(gate.trackSettlement).not.toHaveBeenCalled();
    expect(result.current.lastCharged).toBe(1);
  });

  it.each([
    [new ApiError(429, { code: "credit_limit", message: "No credits" }), "no_credits"],
    [new ApiError(400, { code: "x_user_id_missing", message: "Reconnect" }), "reconnect"],
    [new ApiError(400, { code: "refresh_not_supported", message: "LinkedIn" }), "not_supported"],
    [new ApiError(409, { code: "refresh_active", message: "Busy" }), "busy"],
    [new ApiError(503, { code: "at_capacity", message: "Busy" }), "provider"],
  ])("turns a refusal into a problem: %s → %s", async (error, problem) => {
    const refresh = vi.fn().mockRejectedValue(error);
    const { result } = renderHook(() =>
      useChannelRefresh({ connectionId: "c1", trigger: "user", api: fakeAccountDataApi({ refresh }) }),
    );
    await act(() => result.current.start());
    expect(result.current.problem).toBe(problem);
    expect(result.current.running).toBe(false);
  });

  it("says reconnect when the run itself failed on a dead token", async () => {
    const refresh = vi.fn().mockResolvedValue(
      response({ status: "failed", run: makeRun({ id: "r1", kind: "refresh", status: "failed", error_code: "token_expired" }) as unknown as AccountDataRefreshResponse["run"] }),
    );
    const { result } = renderHook(() =>
      useChannelRefresh({ connectionId: "c1", trigger: "user", api: fakeAccountDataApi({ refresh }) }),
    );
    await act(() => result.current.start());
    expect(result.current.problem).toBe("reconnect");
  });
});
