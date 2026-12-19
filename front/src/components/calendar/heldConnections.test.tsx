import React from "react";
import { describe, expect, it } from "vitest";
import { renderHook } from "@testing-library/react";
import {
  HeldConnectionsProvider,
  useHeldReason,
  useLiveConnectionIds,
} from "./heldConnections";

type Connectorish = { id: string; is_plan_paused?: boolean; suspended?: boolean };

function wrapper(connectors: Connectorish[]) {
  function Wrapper({ children }: { children: React.ReactNode }) {
    return (
      <HeldConnectionsProvider connectors={connectors}>
        {children}
      </HeldConnectionsProvider>
    );
  }
  return Wrapper;
}

describe("useHeldReason", () => {
  it("labels paused and suspended accounts, suspension winning", () => {
    const { result } = renderHook(
      () => ({
        paused: useHeldReason("a"),
        suspended: useHeldReason("b"),
        both: useHeldReason("c"),
        fine: useHeldReason("d"),
        none: useHeldReason(null),
      }),
      {
        wrapper: wrapper([
          { id: "a", is_plan_paused: true },
          { id: "b", suspended: true },
          { id: "c", is_plan_paused: true, suspended: true },
          { id: "d" },
        ]),
      },
    );
    expect(result.current.paused).toBe("paused");
    expect(result.current.suspended).toBe("suspended");
    expect(result.current.both).toBe("suspended");
    expect(result.current.fine).toBeNull();
    expect(result.current.none).toBeNull();
  });
});

describe("useLiveConnectionIds", () => {
  it("drops ids that are no longer on the roster", () => {
    const { result } = renderHook(() => useLiveConnectionIds(["a", "gone"]), {
      wrapper: wrapper([{ id: "a" }, { id: "b" }]),
    });
    expect(result.current).toEqual(["a"]);
  });

  it("passes everything through while the roster is still empty", () => {
    // The calendar page starts with `connectors: []` and fills after a fetch —
    // filtering then would blank a real target for a frame.
    const { result } = renderHook(() => useLiveConnectionIds(["a", "b"]), {
      wrapper: wrapper([]),
    });
    expect(result.current).toEqual(["a", "b"]);
  });

  it("passes everything through outside the provider", () => {
    // Dashboard and post pickers mount the same cards without a roster.
    const { result } = renderHook(() => useLiveConnectionIds(["a", "b"]));
    expect(result.current).toEqual(["a", "b"]);
  });
});
