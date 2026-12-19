// Run a list of async tasks with a maximum number in flight at once.
// Returns the same shape as `Promise.allSettled` so callers can count
// successes/failures uniformly.
export async function runWithConcurrency<T>(
  tasks: Array<() => Promise<T>>,
  concurrency = 5
): Promise<PromiseSettledResult<T>[]> {
  const results: PromiseSettledResult<T>[] = new Array(tasks.length);
  let cursor = 0;

  const workers = Array.from(
    { length: Math.max(1, Math.min(concurrency, tasks.length)) },
    async () => {
      while (true) {
        const i = cursor++;
        if (i >= tasks.length) return;
        try {
          const value = await tasks[i]();
          results[i] = { status: "fulfilled", value };
        } catch (reason) {
          results[i] = { status: "rejected", reason };
        }
      }
    }
  );

  await Promise.all(workers);
  return results;
}
