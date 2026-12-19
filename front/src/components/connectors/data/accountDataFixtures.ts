import type { AccountDataApi } from "@/services/accountData";
import type { AccountDataPrices, AccountDataRun, AccountDataSummary } from "@/types/accountData";

/**
 * Fixtures for the account data suites (Data page, refresh, activity).
 *
 * Test-only, and deliberately free of `vitest` imports so it stays an ordinary
 * module: a test that wants call assertions passes its own `vi.fn()` through
 * `fakeAccountDataApi`'s overrides.
 */

// Mirrors `GET /data` -> `prices`: flat, per refresh.
export const PRICES: AccountDataPrices = {
  refresh: 1,
  voice_refresh: 10,
  charged: true,
};

export function makeRun(overrides: Partial<AccountDataRun> = {}): AccountDataRun {
  return {
    id: "run-1",
    kind: "import",
    trigger: "user",
    mode: "import",
    status: "running",
    requested_posts: 200,
    requested_replies: 200,
    progress: { step: "posts", pct: 43, pages: 9, posts: 180, replies: 0 },
    new_posts: 180,
    new_replies: 0,
    credit_budget: 20,
    credits_charged: null,
    error_code: null,
    source_id: null,
    // Null on everything the user started; only a `scan` row names a product.
    source_kind: null,
    // Null by default, which is the pre-2026-09-11 row: the selection was only
    // ever in `result_json` then, and the landing overwrote it. A test that
    // wants the field states it; leaving it null here is what keeps the
    // fallback chain in `runStreams` under test rather than shadowed.
    streams: null,
    created_at: "2026-07-15T10:29:00Z",
    started_at: "2026-07-15T10:29:00Z",
    completed_at: null,
    ...overrides,
  };
}

export function makeSummary(overrides: Partial<AccountDataSummary> = {}): AccountDataSummary {
  return {
    totals: {
      posts: 312,
      replies: 128,
      // Opt-in and empty.
      received_replies: 0,
      last_updated_at: "2026-07-15T08:30:00Z",
    },
    coverage: {
      posts: {
        total: 312,
        oldest_at: "2026-03-03T00:00:00Z",
        newest_at: "2026-07-15T08:00:00Z",
      },
      replies: {
        total: 128,
        oldest_at: "2026-01-12T00:00:00Z",
        newest_at: "2026-07-14T08:00:00Z",
      },
      received_replies: { total: 0, oldest_at: null, newest_at: null },
    },
    active_run: null,
    last_run: null,
    voice_refreshed_at: "2026-07-10T00:00:00Z",
    voice_ready: true,
    prices: { ...PRICES },
    balance: 150,
    can_run: { ok: true, reason: null },
    ...overrides,
  };
}

/** Every method rejects unless the test stubs it — an unexpected call is loud. */
export function fakeAccountDataApi(overrides: Partial<AccountDataApi> = {}): AccountDataApi {
  const unstubbed =
    (name: string) =>
    async (): Promise<never> => {
      throw new Error(`${name} was called but not stubbed`);
    };

  return {
    base: "/api/accounts",
    getSummary: unstubbed("getSummary"),
    getContent: unstubbed("getContent"),
    refresh: unstubbed("refresh"),
    listRuns: unstubbed("listRuns"),
    getRun: unstubbed("getRun"),
    ...overrides,
  } as AccountDataApi;
}
