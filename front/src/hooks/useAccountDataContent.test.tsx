/**
 * The archive feed's keyset cursor.
 *
 * The undated tail is the whole point of these two tests. X items we could not
 * parse a timestamp for sort last with `posted_at IS NULL`; the hook used to
 * send `before_posted_at: null`, the service dropped the empty parameter, the
 * server re-served page 1 with `has_more: true`, and the insights sentinel
 * span-looped on it. `before_id` alone is what continues inside that tail, and
 * a page that adds no new id stops the feed whatever the server says.
 */
import { describe, expect, it, vi } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";

import { fakeAccountDataApi } from "@/components/connectors/data/accountDataFixtures";
import type { AccountDataApi } from "@/services/accountData";
import type { AccountDataContentItem } from "@/types/accountData";

import { useAccountDataContent } from "./useAccountDataContent";

const COVERAGE = { total: 2, oldest_at: null, newest_at: null };

function item(id: string, timestamp?: string): AccountDataContentItem {
  return {
    id,
    text: `post ${id}`,
    timestamp,
    views: 0,
    likes: 0,
    replies: 0,
    reposts: 0,
    quotes: 0,
  };
}

describe("useAccountDataContent", () => {
  it("sends before_id alone when the last row has no timestamp", async () => {
    const undated = item("p2");
    const getContent = vi.fn(async (..._args: Parameters<AccountDataApi["getContent"]>) => ({
      items: [item("p1", "2026-07-15T08:00:00Z"), undated],
      has_more: true,
      coverage: COVERAGE,
    }));
    const { result } = renderHook(() =>
      useAccountDataContent("conn-1", "posts", {
        api: fakeAccountDataApi({ getContent }),
      }),
    );

    await waitFor(() => expect(result.current.hasMore).toBe(true));
    await act(async () => {
      result.current.loadMore();
    });

    const [, query] = getContent.mock.calls[1];
    expect(query.before_id).toBe("p2");
    expect(query).not.toHaveProperty("before_posted_at");
  });

  it("stops when a page brings back nothing new", async () => {
    const getContent = vi.fn(async () => ({
      items: [item("p1")],
      has_more: true,
      coverage: COVERAGE,
    }));
    const { result } = renderHook(() =>
      useAccountDataContent("conn-1", "posts", {
        api: fakeAccountDataApi({ getContent }),
      }),
    );

    await waitFor(() => expect(result.current.hasMore).toBe(true));
    await act(async () => {
      result.current.loadMore();
    });

    await waitFor(() => expect(result.current.loadingMore).toBe(false));
    expect(result.current.items).toHaveLength(1);
    // Without this the sentinel would re-fire on the same page forever.
    expect(result.current.hasMore).toBe(false);
  });

  it("keeps the requested stream's coverage, not both streams", async () => {
    const getContent = vi.fn(async () => ({
      items: [item("p1", "2026-07-15T08:00:00Z")],
      has_more: false,
      coverage: {
        total: 312,
        oldest_at: "2026-03-03T00:00:00Z",
        newest_at: null,
      },
    }));
    const { result } = renderHook(() =>
      useAccountDataContent("conn-1", "posts", {
        api: fakeAccountDataApi({ getContent }),
      }),
    );

    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.coverage?.total).toBe(312);
  });
});
