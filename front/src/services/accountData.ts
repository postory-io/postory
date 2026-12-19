import { apiRequest } from "@/services/api";
import type {
  AccountDataContentQuery,
  AccountDataFeedPage,
  AccountDataFeedStream,
  AccountDataRefreshRequest,
  AccountDataRefreshResponse,
  AccountDataRun,
  AccountDataRunsPage,
  AccountDataRunsQuery,
  AccountDataSummary,
} from "@/types/accountData";

/**
 * The X account-data API, as a factory rather than loose functions.
 *
 * Every route hangs off `{base}/{connectionId}/data…`, so another page can read
 * the same shapes under its own prefix. A factory is what lets one drawer, one
 * set of hooks and one content view serve each prefix without a branch in
 * every call site.
 */
export function accountDataApi(base = "/api/accounts") {
  const root = (connectionId: string) =>
    `${base}/${encodeURIComponent(connectionId)}/data`;

  return {
    base,

    async getSummary(connectionId: string, signal?: AbortSignal): Promise<AccountDataSummary> {
      return apiRequest<AccountDataSummary>(root(connectionId), { signal });
    },

    /**
     * One page of a feed stream. The item shape follows the stream — archive
     * items for `posts` / `replies`, `AccountDataReceivedReply` for
     * `received_replies` — so the page is typed as either, and
     * `useAccountDataContent` narrows it by the stream it asked for.
     */
    getContent(
      connectionId: string,
      query: AccountDataContentQuery,
      signal?: AbortSignal,
    ): Promise<AccountDataFeedPage<AccountDataFeedStream>> {
      return apiRequest<AccountDataFeedPage<AccountDataFeedStream>>(
        `${root(connectionId)}/content${queryString(query)}`,
        { signal },
      );
    },

    /**
     * Refresh this account's data — 1 credit, or the hour's cache for free
     * (`POST /data/refresh`). Metered, so no gateway retry: a replay of the same
     * `idempotency_key` is the server's job. `quiet` keeps a 429 from opening the
     * global buy-credits dialog (the Analytics page's automatic refresh says it
     * in a banner instead).
     */
    refresh(
      connectionId: string,
      body: AccountDataRefreshRequest,
      { quiet = false }: { quiet?: boolean } = {},
    ): Promise<AccountDataRefreshResponse> {
      return apiRequest<AccountDataRefreshResponse>(`${root(connectionId)}/refresh`, {
        method: "POST",
        body,
        retryIdempotent: false,
        retryTransientStatus: false,
        suppressLimitHandler: quiet,
      });
    },

    async listRuns(
      connectionId: string,
      query: AccountDataRunsQuery = {},
      signal?: AbortSignal,
    ): Promise<AccountDataRunsPage> {
      const page = await apiRequest<AccountDataRunsPage | AccountDataRun[]>(
        `${root(connectionId)}/runs${queryString(query)}`,
        { signal },
      );
      // The route sends `{runs, has_more}` (`XDataRunList`). A bare array is
      // still normalised here rather than in the hook, because other keyset
      // list routes in this codebase send one and this client is copied.
      if (Array.isArray(page)) {
        const limit = query.limit ?? 0;
        return { runs: page, has_more: limit > 0 && page.length >= limit };
      }
      return { runs: page.runs ?? [], has_more: !!page.has_more };
    },

    getRun(connectionId: string, runId: string, signal?: AbortSignal): Promise<AccountDataRun> {
      return apiRequest<AccountDataRun>(
        `${root(connectionId)}/runs/${encodeURIComponent(runId)}`,
        { signal },
      );
    },

  };
}

export type AccountDataApi = ReturnType<typeof accountDataApi>;

/** The owner-scoped instance every hook falls back to. */
export const defaultAccountDataApi: AccountDataApi = accountDataApi();

function queryString(query: object): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === "") continue;
    params.set(key, String(value));
  }
  const encoded = params.toString();
  return encoded ? `?${encoded}` : "";
}

/* ------------------------------------------------------------------ *
 * Change bus
 * ------------------------------------------------------------------ */

type AccountDataChangeListener = (connectionId: string) => void;

const listeners = new Set<AccountDataChangeListener>();

/**
 * "This connection's data changed" as a broadcast, not a prop.
 *
 * A refresh mutates; the accounts list, the account page and the card all show
 * a digest of the same rows and live under different roots. A module-level bus is the same shape
 * `services/accountSlotRequest.ts` uses for the same reason: no provider the
 * accounts page owns can reach a portal it does not render.
 *
 * @returns unsubscribe
 */
export function subscribeAccountDataChanges(cb: AccountDataChangeListener): () => void {
  listeners.add(cb);
  return () => {
    listeners.delete(cb);
  };
}

/** Fired after every mutation — a finished refresh. */
export function emitAccountDataChange(connectionId: string): void {
  for (const listener of [...listeners]) {
    try {
      listener(connectionId);
    } catch {
      // A subscriber that throws must not take the other subscribers, or the
      // mutation that fired the event, down with it.
    }
  }
}
