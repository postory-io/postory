/**
 * After Check now the card follows what the worker does: a pause for credits
 * written a moment after the answer reaches the card (R1b QA), drafts being
 * written are followed until done, then the balance is refetched once.
 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AFTER_CHECK_READS, FOLLOW_INTERVAL_MS, useFeedDrafting } from "@/components/feeds/useFeedDrafting";
import { getFeed, type Feed } from "@/services/feeds";
import { notifyCreditsSpent } from "@/services/usage";
import { IntlWrapper } from "@/test/render";

vi.mock("@/services/feeds", () => ({ getFeed: vi.fn() }));
vi.mock("@/services/usage", () => ({ notifyCreditsSpent: vi.fn() }));
vi.mock("sonner", () => ({ toast: { success: vi.fn() } }));

function feedRow(over: Partial<Feed>): Feed {
  return {
    id: "f1", url: "https://blog.example.com/feed", title: "Blog", site_url: null, connection_ids: ["c1"],
    mode: "draft", is_active: true, status: "active", paused_reason: null, last_error: null, failure_count: 0,
    last_polled_at: null, next_poll_at: null, created_at: null, drafted_count: 0, waiting_count: 0,
    wait_reason: null, wait_until: null, ...over,
  };
}

async function runFollow(start: Feed, minReads: number) {
  const onFeed = vi.fn();
  const { result } = renderHook(() => useFeedDrafting(onFeed), { wrapper: IntlWrapper });
  let done: Promise<void> = Promise.resolve();
  act(() => {
    done = result.current(start, { minReads });
  });
  for (let i = 0; i < 5; i += 1) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(FOLLOW_INTERVAL_MS);
    });
  }
  await act(async () => {
    await done;
  });
  return onFeed;
}

describe("useFeedDrafting", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.mocked(getFeed).mockReset();
    vi.mocked(notifyCreditsSpent).mockReset();
  });
  afterEach(() => vi.useRealTimers());

  it("after a check read as out of credits, the worker's pause reaches the card", async () => {
    // The check's answer: active, one item waiting for credits — nothing being written.
    const answer = feedRow({ waiting_count: 1, wait_reason: "credits" });
    const paused = feedRow({ status: "paused_credits", paused_reason: "credits", waiting_count: 1, wait_reason: "credits" });
    vi.mocked(getFeed).mockResolvedValue(paused);

    const onFeed = await runFollow(answer, AFTER_CHECK_READS);

    expect(getFeed).toHaveBeenCalledTimes(1);
    expect(onFeed).toHaveBeenCalledWith(paused);
  });

  it("follows drafts being written until none waits, then refetches the balance", async () => {
    vi.mocked(getFeed)
      .mockResolvedValueOnce(feedRow({ waiting_count: 1, drafted_count: 1 }))
      .mockResolvedValueOnce(feedRow({ waiting_count: 0, drafted_count: 2 }));

    const onFeed = await runFollow(feedRow({ waiting_count: 2 }), AFTER_CHECK_READS);

    expect(getFeed).toHaveBeenCalledTimes(2);
    expect(onFeed).toHaveBeenLastCalledWith(expect.objectContaining({ drafted_count: 2, waiting_count: 0 }));
    expect(notifyCreditsSpent).toHaveBeenCalledTimes(1);
  });

  it("without a required read, a feed with nothing being written is not re-read", async () => {
    await runFollow(feedRow({ waiting_count: 1, wait_reason: "capped" }), 0);
    expect(getFeed).not.toHaveBeenCalled();
  });
});
