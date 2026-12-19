/**
 * A connect that finished in another tab counts only when it is NEW: a user
 * adding a second X account already has the first, and treating that one as
 * the result would move them on before they had connected anything.
 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ConnectorResponse } from "@/types/connector";

const svc = vi.hoisted(() => ({ listConnectors: vi.fn() }));
vi.mock("@/services/connectors", () => svc);

import {
  CONNECTION_POLL_MS,
  CONNECTION_POLL_WINDOW_MS,
  useConnectionAppeared,
} from "@/hooks/useConnectionAppeared";

const conn = (id: string, platform = "x") => ({ id, platform }) as ConnectorResponse;
const list = (...connectors: ConnectorResponse[]) => ({ connectors });

/** Let the awaited list read settle inside act. */
const flush = () => act(async () => {});

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  svc.listConnectors.mockReset();
});

describe("useConnectionAppeared", () => {
  it("fires once for a connection that was not there when the attempt armed", async () => {
    svc.listConnectors
      .mockResolvedValueOnce(list(conn("old-x")))
      .mockResolvedValue(list(conn("old-x"), conn("new-x")));
    const onAppeared = vi.fn();

    renderHook(() => useConnectionAppeared("x", 1, onAppeared));
    await flush(); // baseline
    expect(onAppeared).not.toHaveBeenCalled();

    await act(async () => {
      vi.advanceTimersByTime(CONNECTION_POLL_MS);
    });

    expect(onAppeared).toHaveBeenCalledExactlyOnceWith(conn("new-x"));
    await act(async () => {
      vi.advanceTimersByTime(CONNECTION_POLL_MS * 3);
    });
    expect(onAppeared).toHaveBeenCalledTimes(1); // stopped
  });

  it("never counts a pre-existing connection, nor another platform's new one", async () => {
    svc.listConnectors
      .mockResolvedValueOnce(list(conn("old-x")))
      .mockResolvedValue(list(conn("old-x"), conn("new-threads", "threads")));
    const onAppeared = vi.fn();

    renderHook(() => useConnectionAppeared("x", 1, onAppeared));
    await flush();
    await act(async () => {
      vi.advanceTimersByTime(CONNECTION_POLL_MS * 4);
    });

    expect(onAppeared).not.toHaveBeenCalled();
  });

  it("checks at once when the user comes back to the tab", async () => {
    svc.listConnectors
      .mockResolvedValueOnce(list())
      .mockResolvedValue(list(conn("new-x")));
    const onAppeared = vi.fn();

    renderHook(() => useConnectionAppeared("x", 1, onAppeared));
    await flush();
    await act(async () => {
      window.dispatchEvent(new Event("focus"));
    });

    expect(onAppeared).toHaveBeenCalledExactlyOnceWith(conn("new-x"));
  });

  it("does nothing while no attempt is in flight, and gives up after the state's lifetime", async () => {
    svc.listConnectors.mockResolvedValue(list());
    const onAppeared = vi.fn();

    const { rerender } = renderHook(({ p }) => useConnectionAppeared(p, 1, onAppeared), {
      initialProps: { p: null as string | null },
    });
    await flush();
    expect(svc.listConnectors).not.toHaveBeenCalled();

    rerender({ p: "x" });
    await flush();
    await act(async () => {
      vi.advanceTimersByTime(CONNECTION_POLL_WINDOW_MS + CONNECTION_POLL_MS);
    });
    const reads = svc.listConnectors.mock.calls.length;
    svc.listConnectors.mockResolvedValue(list(conn("late-x")));
    await act(async () => {
      vi.advanceTimersByTime(CONNECTION_POLL_MS * 3);
    });

    expect(svc.listConnectors.mock.calls.length).toBe(reads);
    expect(onAppeared).not.toHaveBeenCalled();
  });

  it("tells the caller once when the window ends, even from a hidden tab that polls nothing", async () => {
    svc.listConnectors.mockResolvedValue(list());
    const onExpired = vi.fn();

    renderHook(() => useConnectionAppeared("x", 1, vi.fn(), onExpired));
    await flush();
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    await act(async () => {
      vi.advanceTimersByTime(CONNECTION_POLL_WINDOW_MS - 1);
    });
    expect(onExpired).not.toHaveBeenCalled();

    await act(async () => {
      vi.advanceTimersByTime(CONNECTION_POLL_MS * 3);
      window.dispatchEvent(new Event("focus"));
    });

    expect(onExpired).toHaveBeenCalledTimes(1);
  });

  it("re-arms for a retry of the same platform: a fresh baseline and a fresh window", async () => {
    svc.listConnectors.mockResolvedValue(list(conn("old-x")));
    const onAppeared = vi.fn();
    const onExpired = vi.fn();

    const { rerender } = renderHook(
      ({ attempt }) => useConnectionAppeared("x", attempt, onAppeared, onExpired),
      { initialProps: { attempt: 1 } },
    );
    await flush();
    await act(async () => {
      vi.advanceTimersByTime(CONNECTION_POLL_WINDOW_MS + CONNECTION_POLL_MS);
    });
    expect(onExpired).toHaveBeenCalledTimes(1); // the first attempt is dead

    rerender({ attempt: 2 }); // the user taps Connect X again
    await flush(); // its baseline
    svc.listConnectors.mockResolvedValue(list(conn("old-x"), conn("new-x")));
    await act(async () => {
      vi.advanceTimersByTime(CONNECTION_POLL_MS);
    });

    expect(onAppeared).toHaveBeenCalledExactlyOnceWith(conn("new-x"));
    expect(onExpired).toHaveBeenCalledTimes(1);
  });
});
