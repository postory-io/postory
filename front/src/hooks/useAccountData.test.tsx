/**
 * The summary hook's request discipline.
 *
 * One mutation reaches this hook from several directions at once — the drawer's
 * own callback, the change bus, a tab coming back to the front — and every one
 * of them used to be its own `GET /data`. The two things that must both hold:
 * overlapping triggers cost at most ONE extra request, and the last one still
 * observes the mutation (a plain "drop while busy" would lose it).
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";

import { deferredQueue } from "@/test/support/deferred";
import {
  fireVisibilityChange,
  restoreVisibility,
  setHidden,
} from "@/test/support/visibility";
import {
  fakeAccountDataApi,
  makeSummary,
} from "@/components/connectors/data/accountDataFixtures";
import type { AccountDataSummary } from "@/types/accountData";

import { useAccountData } from "./useAccountData";

afterEach(restoreVisibility);

describe("useAccountData", () => {
  it("collapses overlapping reloads into one in-flight request and one trailing one", async () => {
    const queue = deferredQueue<AccountDataSummary>();
    const getSummary = vi.fn(() => queue.next());

    const { result } = renderHook(() =>
      useAccountData("conn-1", { api: fakeAccountDataApi({ getSummary }) }),
    );

    // Mount reads once.
    expect(getSummary).toHaveBeenCalledTimes(1);
    await act(async () => {
      queue.at(0).resolve(makeSummary());
    });

    // Three triggers while nothing is settled: the first goes out, the other
    // two collapse into a single trailing read.
    await act(async () => {
      void result.current.reload();
      void result.current.reload();
      void result.current.reload();
    });
    expect(getSummary).toHaveBeenCalledTimes(2);

    await act(async () => {
      queue.at(1).resolve(makeSummary({ balance: 140 }));
    });
    // The trailing read fires — the queued triggers are not dropped, which is
    // what guarantees the final state reflects the mutation that caused them.
    expect(getSummary).toHaveBeenCalledTimes(3);

    await act(async () => {
      queue.at(2).resolve(makeSummary({ balance: 130 }));
    });
    // ...and exactly one of them, not one per trigger.
    expect(getSummary).toHaveBeenCalledTimes(3);
    expect(result.current.summary?.balance).toBe(130);
  });

  it("re-reads the summary when the tab comes back to the front", async () => {
    const getSummary = vi.fn(async () => makeSummary());
    renderHook(() => useAccountData("conn-1", { api: fakeAccountDataApi({ getSummary }) }));
    await waitFor(() => expect(getSummary).toHaveBeenCalledTimes(1));

    // Going away changes nothing — there is nothing to re-read for a tab
    // nobody is looking at.
    await act(async () => {
      setHidden(true);
      fireVisibilityChange();
    });
    expect(getSummary).toHaveBeenCalledTimes(1);

    // Coming back does: a sweep or a scan may have started a run in the
    // meantime, and without this the open drawer learns about it only when its
    // own "start" is refused with a 409.
    await act(async () => {
      setHidden(false);
      fireVisibilityChange();
    });
    await waitFor(() => expect(getSummary).toHaveBeenCalledTimes(2));
  });

  it("stays silent while disabled, visibility included", async () => {
    const getSummary = vi.fn(async () => makeSummary());
    renderHook(() =>
      useAccountData("conn-1", { api: fakeAccountDataApi({ getSummary }), enabled: false }),
    );

    await act(async () => {
      setHidden(false);
      fireVisibilityChange();
    });
    expect(getSummary).not.toHaveBeenCalled();
  });
});
