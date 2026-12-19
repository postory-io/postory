/**
 * The run-history keyset hook.
 *
 * Both tests here are regressions the hook actually shipped with:
 * it read `page.items` while `GET /data/runs` sends `{runs, has_more}`
 * (`XDataRunList`), so `setRuns(undefined)` reached the run list and it
 * threw on `runs.filter`; and a page that added no new row still trusted the
 * server's `has_more`, so "Load more" could never settle.
 */
import { describe, expect, it, vi } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";

import { fakeAccountDataApi, makeRun } from "@/components/connectors/data/accountDataFixtures";

import { useAccountDataRuns } from "./useAccountDataRuns";

describe("useAccountDataRuns", () => {
  it("reads the wire's `runs` key", async () => {
    const listRuns = vi.fn(async () => ({
      runs: [makeRun({ id: "r1" }), makeRun({ id: "r2" })],
      has_more: false,
    }));
    const { result } = renderHook(() =>
      useAccountDataRuns("conn-1", { api: fakeAccountDataApi({ listRuns }) }),
    );

    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.runs.map((r) => r.id)).toEqual(["r1", "r2"]);
    expect(result.current.hasMore).toBe(false);
  });

  it("stops paging when a page brings back nothing new", async () => {
    const first = makeRun({ id: "r1" });
    const listRuns = vi.fn(async () => ({ runs: [first], has_more: true }));
    const { result } = renderHook(() =>
      useAccountDataRuns("conn-1", { api: fakeAccountDataApi({ listRuns }) }),
    );

    await waitFor(() => expect(result.current.hasMore).toBe(true));
    await act(async () => {
      result.current.loadMore();
    });

    await waitFor(() => expect(result.current.loadingMore).toBe(false));
    // The same row came back: no duplicate, and no invitation to ask again.
    expect(result.current.runs).toHaveLength(1);
    expect(result.current.hasMore).toBe(false);
  });
});
