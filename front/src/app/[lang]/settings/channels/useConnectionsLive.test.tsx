/**
 * The accounts list's data-run toast.
 *
 * `active_run` clearing means the run ENDED — it clears on failed, cancelled
 * and reset runs too. The page used to celebrate every one of them with a green
 * "Channel ready", which is the one line it must never print after an import
 * failed. `data_summary.last_status` is on the wire; it is what decides.
 */
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";

import {
  fakeAccountDataApi,
  makeRun,
} from "@/components/connectors/data/accountDataFixtures";
import { fireToastAction } from "@/test/fakes/toast";
import { IntlWrapper } from "@/test/render/providers";
import { mockRouter } from "@/test/setup";

import { MAX_ACTIVE_POLL_MS } from "@/lib/pollCeiling";
import type { AccountDataApi } from "@/services/accountData";
import { makeXConnector } from "@/test/factories/connectors";
import { advance, freezeAt } from "@/test/support/time";
import {
  fireVisibilityChange,
  restoreVisibility,
  setHidden,
} from "@/test/support/visibility";
import type { ConnectorDataSummary } from "@/types/accountData";
import type { ConnectorResponse } from "@/types/connector";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
const refreshUsage = vi.hoisted(() => vi.fn(async () => {}));
vi.mock("@/contexts/CalendarGateContext", () => ({
  useOptionalCalendarGate: () => ({ refreshUsage }),
}));

import { TRAINING_TOAST_ID, useConnectionsLive } from "./useConnectionsLive";

const CONNECTION_ID = "conn-live-1";

/**
 * A bare `vi.fn()` widens to `Mock<Procedure | Constructable>`, which is not
 * callable as the api's own method and so cannot be handed to
 * `fakeAccountDataApi`. Naming the method's signature is the fix; a cast would
 * only hide it.
 */
type GetRunMock = Mock<AccountDataApi["getRun"]>;

function summary(overrides: Partial<ConnectorDataSummary> = {}): ConnectorDataSummary {
  return {
    posts: 312,
    replies: 128,
    last_updated_at: "2026-09-10T08:00:00Z",
    refreshed_at: "2026-09-10T08:00:00Z",
    active_run: null,
    last_status: "completed",
    ...overrides,
  };
}

function connection(data_summary: ConnectorDataSummary): ConnectorResponse {
  return makeXConnector({ id: CONNECTION_ID, data_summary });
}

/**
 * Mount with a run in flight, then re-render with it finished. `getRun` is what
 * the page reads the finished run's deltas from; the fake rejects if unstubbed.
 */
function finishRun(
  last_status: ConnectorDataSummary["last_status"],
  getRun = vi.fn(),
) {
  const running = connection(
    summary({ active_run: { id: "run-1", kind: "import", pct: 40 }, last_status: null }),
  );
  const api = fakeAccountDataApi({ getRun });
  const { rerender } = renderHook(
    ({ connections }: { connections: ConnectorResponse[] }) =>
      useConnectionsLive({ connections, reload: vi.fn(), api }),
    { initialProps: { connections: [running] }, wrapper: IntlWrapper },
  );
  rerender({ connections: [connection(summary({ last_status }))] });
  return getRun;
}

describe("useConnectionsLive — a data run finishing", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("refreshes the balance when this list is the run's terminal watcher", async () => {
    finishRun("completed", vi.fn().mockResolvedValue(makeRun({ status: "completed" })));
    expect(refreshUsage).toHaveBeenCalledOnce();
  });

  it("reports what the finished run added and cost, not the account's totals", async () => {
    const { toast } = await import("sonner");
    const getRun = finishRun(
      "completed",
      vi.fn().mockResolvedValue(
        makeRun({
          status: "completed",
          streams: ["posts", "replies"],
          new_posts: 12,
          new_replies: 3,
          credits_charged: 1,
        }),
      ),
    );
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        "Updated · +12 posts · +3 replies · 1 credit used",
        expect.objectContaining({ id: "account-data-run-run-1" }),
      ),
    );
    expect(getRun).toHaveBeenCalledWith(CONNECTION_ID, "run-1");
  });

  it("says a partial run only partly updated", async () => {
    const { toast } = await import("sonner");
    finishRun(
      "partial",
      vi.fn().mockResolvedValue(
        makeRun({ status: "partial", streams: ["posts"], new_posts: 4, credits_charged: 0 }),
      ),
    );
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        "Partly updated · +4 posts",
        expect.anything(),
      ),
    );
  });

  it("still confirms the run when its numbers cannot be read", async () => {
    const { toast } = await import("sonner");
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    finishRun("completed", vi.fn().mockRejectedValue(new Error("offline")));
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        "Channel data updated",
        expect.anything(),
      ),
    );
    consoleError.mockRestore();
  });

  it("never says the account is ready after a failed run", async () => {
    const { toast } = await import("sonner");
    const getRun = finishRun("failed");
    expect(toast.success).not.toHaveBeenCalled();
    expect(toast.error).toHaveBeenCalledOnce();
    expect(getRun).not.toHaveBeenCalled();
  });

  it("says nothing at all when the user cancelled the run", async () => {
    const { toast } = await import("sonner");
    finishRun("cancelled");
    expect(toast.success).not.toHaveBeenCalled();
    expect(toast.error).not.toHaveBeenCalled();
  });
});

/**
 * Land a run with full control over the digest on BOTH sides of the transition:
 * the one on screen while it walked (which is where "had this connection ever
 * landed data?" is answered from) and the one that reports it.
 */
function land({
  before = null,
  after,
  getRun,
}: {
  before?: ConnectorDataSummary["last_status"];
  after: Partial<ConnectorDataSummary>;
  getRun?: GetRunMock;
}) {
  const running = connection(
    summary({
      active_run: { id: "run-1", kind: "import", mode: "import", pct: 40 },
      last_status: before,
    }),
  );
  const api = fakeAccountDataApi(getRun ? { getRun } : {});
  const { rerender } = renderHook(
    ({ connections }: { connections: ConnectorResponse[] }) =>
      useConnectionsLive({ connections, reload: vi.fn(), api }),
    { initialProps: { connections: [running] }, wrapper: IntlWrapper },
  );
  rerender({
    connections: [connection(summary({ active_run: null, ...after }))],
  });
}

describe("useConnectionsLive — a failed run explains itself", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("says why, from the digest, without reading the run", async () => {
    const { toast } = await import("sonner");
    land({ after: { last_status: "failed", last_error_code: "at_capacity" } });
    expect(toast.error).toHaveBeenCalledWith(
      "Import failed · provider busy",
      // The SAME id the drawer's toast uses, so a drawer open on this page
      // cannot print the failure twice.
      expect.objectContaining({ id: "account-data-run-run-1" }),
    );
  });

  it("falls back to the server's sentence, never to a raw code", async () => {
    const { toast } = await import("sonner");
    land({
      after: {
        last_status: "failed",
        last_error_code: "brand_new_code",
        last_error_message: "X returned nothing for this account.",
      },
    });
    expect(toast.error).toHaveBeenCalledWith(
      "Import failed · X returned nothing for this account.",
      expect.anything(),
    );
  });

  it("reports a cancel neutrally instead of saying nothing", async () => {
    const { toast } = await import("sonner");
    land({ after: { last_status: "cancelled", last_error_code: "cancelled" } });
    expect(toast.error).not.toHaveBeenCalled();
    expect(toast.success).not.toHaveBeenCalled();
    expect(toast.info).toHaveBeenCalledWith(
      "Import cancelled",
      expect.objectContaining({ id: "account-data-run-run-1" }),
    );
  });
});

describe("useConnectionsLive — the first import's next step", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  const finished = (): GetRunMock =>
    vi.fn<AccountDataApi["getRun"]>().mockResolvedValue(
      makeRun({
        status: "completed",
        streams: ["posts"],
        new_posts: 12,
        credits_charged: 1,
      }),
    );

  it("offers the AI apps page when the connection had never landed data", async () => {
    const { toast } = await import("sonner");
    // `last_status: null` while the run walked = no terminal run before it.
    land({ before: null, after: { last_status: "completed" }, getRun: finished() });
    await waitFor(() => expect(toast.success).toHaveBeenCalled());
    fireToastAction(toast.success as Mock);
    expect(mockRouter.push).toHaveBeenCalledWith("/settings/ai-apps");
  });

  it("does not offer it again once the connection has data", async () => {
    const { toast } = await import("sonner");
    land({
      before: "completed",
      after: { last_status: "completed" },
      getRun: finished(),
    });
    await waitFor(() => expect(toast.success).toHaveBeenCalled());
    const options = (toast.success as Mock).mock.calls.at(-1)?.[1];
    expect(options?.action).toBeUndefined();
  });
});

describe("useConnectionsLive — the analysis toast", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  function analyse(processing_status: ConnectorResponse["processing_status"]) {
    const row = (status: ConnectorResponse["processing_status"]) =>
      makeXConnector({ id: CONNECTION_ID, processing_status: status });
    const { rerender } = renderHook(
      ({ connections }: { connections: ConnectorResponse[] }) =>
        useConnectionsLive({ connections, reload: vi.fn() }),
      { initialProps: { connections: [row("processing")] }, wrapper: IntlWrapper },
    );
    return () => rerender({ connections: [row(processing_status)] });
  }

  it("goes when the analysis fails: the card says Error, nothing else", async () => {
    const { toast } = await import("sonner");
    const settle = analyse("error");
    expect(toast.loading).toHaveBeenCalledWith(expect.any(String), expect.objectContaining({ id: TRAINING_TOAST_ID }));
    vi.mocked(toast.dismiss).mockClear();
    settle();
    expect(toast.dismiss).toHaveBeenCalledWith(TRAINING_TOAST_ID);
    expect(toast.success).not.toHaveBeenCalled();
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("still says the posts are analysed when it completes", async () => {
    const { toast } = await import("sonner");
    analyse("completed")();
    expect(toast.dismiss).toHaveBeenCalledWith(TRAINING_TOAST_ID);
    expect(toast.success).toHaveBeenCalledOnce();
  });

  it("a list with nothing being analysed takes down a toast a connect left", async () => {
    const { toast } = await import("sonner");
    renderHook(
      () => useConnectionsLive({ connections: [makeXConnector({ id: CONNECTION_ID })], reload: vi.fn() }),
      { wrapper: IntlWrapper },
    );
    expect(toast.dismiss).toHaveBeenCalledWith(TRAINING_TOAST_ID);
  });
});

/** A list with one import in flight — the 3 s cadence. */
function running(): ConnectorResponse[] {
  return [
    connection(
      summary({ active_run: { id: "run-1", kind: "import", pct: 40 }, last_status: null }),
    ),
  ];
}

describe("useConnectionsLive — the poll", () => {
  afterEach(restoreVisibility);

  it("keeps ONE timer across responses instead of restarting it on every one", async () => {
    const clock = freezeAt();
    const reload = vi.fn();
    const { rerender } = renderHook(
      ({ connections }: { connections: ConnectorResponse[] }) =>
        useConnectionsLive({ connections, reload }),
      { initialProps: { connections: running() }, wrapper: IntlWrapper },
    );

    await act(async () => {
      await advance(2000);
    });
    // A poll response lands mid-period: a fresh array, the same state. Keyed on
    // `[connections]` the interval was torn down here and rebuilt, so the two
    // seconds already served were thrown away and the real cadence was "3 s
    // after whenever the last response arrived".
    rerender({ connections: running() });
    await act(async () => {
      await advance(1000);
    });
    expect(reload).toHaveBeenCalledTimes(1);

    clock.restore();
  });

  it("pauses while the tab is hidden and reads immediately when it returns", async () => {
    const clock = freezeAt();
    const reload = vi.fn();
    renderHook(() => useConnectionsLive({ connections: running(), reload }), { wrapper: IntlWrapper });

    await act(async () => {
      setHidden(true);
      fireVisibilityChange();
      await advance(9000);
    });
    expect(reload).not.toHaveBeenCalled();

    await act(async () => {
      setHidden(false);
      fireVisibilityChange();
      await advance(0);
    });
    expect(reload).toHaveBeenCalledTimes(1);

    clock.restore();
  });

  it("stops at the 30-minute visible ceiling", async () => {
    const clock = freezeAt();
    const reload = vi.fn();
    renderHook(() => useConnectionsLive({ connections: running(), reload }), { wrapper: IntlWrapper });

    await act(async () => {
      await advance(MAX_ACTIVE_POLL_MS + 10_000);
    });
    const atCeiling = reload.mock.calls.length;
    expect(atCeiling).toBeGreaterThan(0);

    // A run that never lands must not leave the tab asking for the whole
    // accounts list every three seconds for the rest of the session.
    await act(async () => {
      await advance(60_000);
    });
    expect(reload).toHaveBeenCalledTimes(atCeiling);

    clock.restore();
  });

  it("never starts a timer when nothing is running", async () => {
    const clock = freezeAt();
    const reload = vi.fn();
    renderHook(
      () => useConnectionsLive({ connections: [connection(summary())], reload }),
      { wrapper: IntlWrapper },
    );

    await act(async () => {
      await advance(30_000);
    });
    expect(reload).not.toHaveBeenCalled();

    clock.restore();
  });
});
