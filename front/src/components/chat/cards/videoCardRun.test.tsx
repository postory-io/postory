import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { reportClientError } from "@/lib/reportClientError";
import { getAiVideoGeneration, type AiVideoGeneration } from "@/services/aiVideos";
import { notifyCreditsSpent } from "@/services/usage";

import { fromPoll, useVideoCardRun, VIDEO_CARD_POLL_MS } from "./videoCardRun";

vi.mock("@/services/aiVideos", () => ({ getAiVideoGeneration: vi.fn() }));
vi.mock("@/services/usage", () => ({ notifyCreditsSpent: vi.fn() }));
vi.mock("@/lib/reportClientError", () => ({ reportClientError: vi.fn() }));

const running: AiVideoGeneration = {
  id: "old-finalizer", status: "finalizing", model: "x-ai/grok-imagine-video-1.5-lite",
  prompt: "", aspect: "9:16", duration_s: 6, resolution: "720p", sound: true,
  price_credits: 20, credits_charged: 0, expected_seconds: 41,
  target: "chat", target_unplaced: false, created_at: "2026-12-04T00:00:00Z",
};

afterEach(() => { vi.useRealTimers(); vi.clearAllMocks(); });

describe("video card polling follows the server's bounded lifecycle", () => {
  it.each(["succeeded", "failed"] as const)("keeps following beyond 25 minutes until the server says %s", async (status) => {
    vi.useFakeTimers();
    const settled = vi.fn();
    vi.mocked(getAiVideoGeneration).mockResolvedValue(running);
    const { result, unmount } = renderHook(() => useVideoCardRun(fromPoll(running), settled));
    vi.setSystemTime(Date.now() + 26 * 60 * 1000);
    await act(async () => { await vi.advanceTimersByTimeAsync(VIDEO_CARD_POLL_MS); });
    expect(result.current.generation?.status).toBe("finalizing");
    vi.mocked(getAiVideoGeneration).mockResolvedValue({ ...running, status, error_code: status === "failed" ? "timeout" : null });
    await act(async () => { await vi.advanceTimersByTimeAsync(VIDEO_CARD_POLL_MS); });
    expect(result.current.generation?.status).toBe(status);
    expect(settled).toHaveBeenCalledTimes(1);
    expect(notifyCreditsSpent).toHaveBeenCalledTimes(status === "succeeded" ? 1 : 0);
    const calls = vi.mocked(getAiVideoGeneration).mock.calls.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(VIDEO_CARD_POLL_MS * 2); });
    expect(getAiVideoGeneration).toHaveBeenCalledTimes(calls);
    unmount();
  });

  it("retries a missed late poll and still receives the terminal state", async () => {
    vi.useFakeTimers();
    vi.mocked(getAiVideoGeneration).mockRejectedValueOnce(new Error("temporary restart"));
    const { result, unmount } = renderHook(() => useVideoCardRun(fromPoll(running)));
    vi.setSystemTime(Date.now() + 26 * 60 * 1000);
    await act(async () => { await vi.advanceTimersByTimeAsync(VIDEO_CARD_POLL_MS); });
    expect(reportClientError).toHaveBeenCalledTimes(1);
    vi.mocked(getAiVideoGeneration).mockResolvedValue({ ...running, status: "failed", error_code: "timeout" });
    await act(async () => { await vi.advanceTimersByTimeAsync(VIDEO_CARD_POLL_MS); });
    expect(result.current.generation?.status).toBe("failed");
    unmount();
  });
});
