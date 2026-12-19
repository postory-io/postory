import { afterEach, describe, expect, it, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";

import { ApiError } from "@/services/api";
import { advance, freezeAt } from "@/test/support/time";
import { restoreVisibility, setHidden } from "@/test/support/visibility";
import {
  fakeAccountDataApi,
  makeRun,
} from "@/components/connectors/data/accountDataFixtures";
import type { AccountDataRun } from "@/types/accountData";

import { useAccountDataRun } from "./useAccountDataRun";

/** Each call takes the next value, then repeats the last one forever. */
function responses(...runs: AccountDataRun[]) {
  let index = 0;
  return vi.fn(async () => runs[Math.min(index++, runs.length - 1)]);
}

afterEach(restoreVisibility);

describe("useAccountDataRun", () => {
  it("paints the seeded run, polls to a terminal status, then stops", async () => {
    const clock = freezeAt();
    const seed = makeRun({ status: "pending", progress: null });
    const getRun = responses(
      makeRun({ status: "running" }),
      makeRun({ status: "completed", completed_at: "2026-07-15T10:31:00Z" }),
    );
    const onTerminal = vi.fn();

    const { result } = renderHook(() =>
      useAccountDataRun("conn-1", "run-1", {
        api: fakeAccountDataApi({ getRun }),
        initialRun: seed,
        onTerminal,
      }),
    );

    // Seeded synchronously — no frame of empty drawer before the first poll.
    expect(result.current.run?.status).toBe("pending");
    expect(result.current.isLoading).toBe(false);

    await act(async () => {
      await advance(0);
    });
    expect(result.current.run?.status).toBe("running");

    await act(async () => {
      await advance(1000);
    });
    expect(result.current.run?.status).toBe("completed");
    expect(onTerminal).toHaveBeenCalledOnce();

    // Terminal means terminal: no further requests, ever.
    const callsAtRest = getRun.mock.calls.length;
    await act(async () => {
      await advance(5000);
    });
    expect(getRun).toHaveBeenCalledTimes(callsAtRest);
    clock.restore();
  });

  it("gives up after three consecutive 404s", async () => {
    const clock = freezeAt();
    const getRun = vi.fn(async () => {
      throw new ApiError(404, "gone");
    });

    const { result } = renderHook(() =>
      useAccountDataRun("conn-1", "run-1", { api: fakeAccountDataApi({ getRun }) }),
    );

    await act(async () => {
      await advance(0);
    });
    expect(result.current.notFound).toBe(false);

    await act(async () => {
      await advance(1000);
    });
    await act(async () => {
      await advance(1000);
    });

    expect(getRun).toHaveBeenCalledTimes(3);
    expect(result.current.notFound).toBe(true);

    await act(async () => {
      await advance(5000);
    });
    expect(getRun).toHaveBeenCalledTimes(3);
    clock.restore();
  });

  it("stays quiet on a single transient blip while a run is on screen", async () => {
    const clock = freezeAt();
    let calls = 0;
    const getRun = vi.fn(async () => {
      calls += 1;
      if (calls === 2) throw new Error("network");
      return makeRun({ status: "running" });
    });

    const { result } = renderHook(() =>
      useAccountDataRun("conn-1", "run-1", { api: fakeAccountDataApi({ getRun }) }),
    );

    await act(async () => {
      await advance(0);
    });
    await act(async () => {
      await advance(1000);
    });

    expect(result.current.error).toBeNull();
    expect(result.current.run?.status).toBe("running");
    clock.restore();
  });

  it("does not poll while the tab is hidden, and resumes the moment it returns", async () => {
    const clock = freezeAt();
    setHidden(true);
    const getRun = responses(makeRun({ status: "running" }));

    renderHook(() =>
      useAccountDataRun("conn-1", "run-1", { api: fakeAccountDataApi({ getRun }) }),
    );

    await act(async () => {
      await advance(3000);
    });
    expect(getRun).not.toHaveBeenCalled();

    setHidden(false);
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
      await advance(0);
    });
    expect(getRun).toHaveBeenCalled();
    clock.restore();
  });

  it("stops entirely when disabled", async () => {
    const clock = freezeAt();
    const getRun = responses(makeRun({ status: "running" }));

    renderHook(() =>
      useAccountDataRun("conn-1", "run-1", {
        api: fakeAccountDataApi({ getRun }),
        enabled: false,
      }),
    );

    await act(async () => {
      await advance(3000);
    });
    expect(getRun).not.toHaveBeenCalled();
    clock.restore();
  });
});
