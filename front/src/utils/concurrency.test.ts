/**
 * `runWithConcurrency` is the fan-out primitive behind bulk calendar operations and
 * multi-file media upload. Three guarantees the callers depend on:
 *
 *  1. Results come back BY INDEX, never in completion order — the caller pairs
 *     `results[i]` with `tasks[i]` to say which upload failed.
 *  2. It resolves with `PromiseSettledResult[]` and never rejects, so one failed
 *     upload out of ten does not abandon the other nine.
 *  3. The in-flight cap is real. It exists because the browser and the presign
 *     endpoint both fall over when 40 uploads start at once.
 */
import { describe, expect, test } from "vitest";

import { runWithConcurrency } from "./concurrency";

/** A task that records how many are in flight while it runs. */
function instrument() {
  const state = { inFlight: 0, max: 0, order: [] as number[] };
  const task = (index: number, ms = 0) => async () => {
    state.inFlight += 1;
    state.max = Math.max(state.max, state.inFlight);
    state.order.push(index);
    await new Promise((resolve) => setTimeout(resolve, ms));
    state.inFlight -= 1;
    return index;
  };
  return { state, task };
}

describe("runWithConcurrency", () => {
  // P0. Completion order is not result order.
  test("results are in task order, not completion order", async () => {
    const delays = [40, 0, 30, 0, 10];
    const tasks = delays.map(
      (ms, i) => () =>
        new Promise<number>((resolve) => setTimeout(() => resolve(i), ms)),
    );

    const results = await runWithConcurrency(tasks, 2);

    expect(results).toHaveLength(5);
    expect(results.map((r) => r.status)).toEqual(Array(5).fill("fulfilled"));
    expect(results.map((r) => (r as PromiseFulfilledResult<number>).value)).toEqual([
      0, 1, 2, 3, 4,
    ]);
  });

  // P0. A rejection lands at ITS index and the overall promise still
  // resolves, which is what lets the caller report "3 of 10 failed".
  test("a rejected task is recorded at its index and does not reject the whole run", async () => {
    const boom = new Error("boom");
    const tasks = [
      async () => "a",
      async () => {
        throw boom;
      },
      async () => "c",
    ];

    const results = await runWithConcurrency(tasks, 2);

    expect(results[0]).toEqual({ status: "fulfilled", value: "a" });
    expect(results[1]).toEqual({ status: "rejected", reason: boom });
    expect(results[2]).toEqual({ status: "fulfilled", value: "c" });
  });

  // P0. The cap is the whole point of the function.
  test("never runs more than `concurrency` tasks at once", async () => {
    const { state, task } = instrument();
    const tasks = Array.from({ length: 10 }, (_, i) => task(i, 5));

    const results = await runWithConcurrency(tasks, 3);

    expect(state.max).toBe(3);
    expect(state.inFlight).toBe(0);
    expect(results).toHaveLength(10);
    expect(results.every((r) => r.status === "fulfilled")).toBe(true);
  });

  // An empty selection is the normal "user deselected everything" case.
  test("an empty task list resolves to an empty array", async () => {
    await expect(runWithConcurrency([], 5)).resolves.toEqual([]);
  });

  // `Math.max(1, …)` means a zero or negative cap degrades to SERIAL
  // execution rather than to zero workers, which would hang forever.
  test.each([0, -1])("concurrency %i still runs every task, one at a time", async (limit) => {
    const { state, task } = instrument();
    const tasks = Array.from({ length: 4 }, (_, i) => task(i, 2));

    const results = await runWithConcurrency(tasks, limit);

    expect(results.map((r) => (r as PromiseFulfilledResult<number>).value)).toEqual([0, 1, 2, 3]);
    expect(state.max).toBe(1);
  });

  // `Math.min(concurrency, tasks.length)` caps the worker count at the task
  // count, so an over-large limit never spawns idle workers.
  test("a concurrency far above the task count runs exactly the tasks there are", async () => {
    const { state, task } = instrument();
    const tasks = Array.from({ length: 3 }, (_, i) => task(i, 5));

    const results = await runWithConcurrency(tasks, 100);

    expect(state.max).toBe(3);
    expect(results).toHaveLength(3);
  });

  test("defaults to five in flight when no limit is given", async () => {
    const { state, task } = instrument();
    const tasks = Array.from({ length: 12 }, (_, i) => task(i, 5));

    await runWithConcurrency(tasks);

    expect(state.max).toBe(5);
  });
});
