/**
 * A newcomer's Studio chat starts with an account chosen.
 *
 * With nothing stored and nothing chosen, the composer writes for the first
 * usable account (`autoPickConnectionId`) once the connections are known; a
 * stored account, an explicit choice and an explicit "none" all still win.
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it } from "vitest";

import { ReferenceDataContext } from "@/contexts/ReferenceDataContext";
import { autoPickConnectionId } from "@/lib/connectorStatus";
import { makeReferenceData } from "@/test/factories/reference";
import { readStorage } from "@/test/fakes/storage";
import { makeReferenceValue } from "@/test/render/providers";
import type { ConnectorResponse } from "@/types/connector";

import { useChatInputState } from "./useChatInputState";

const STORAGE_KEY = "chatInputPreferences";
const CURRENT_VERSION = 21;

type Conn = Pick<ConnectorResponse, "id" | "token_status" | "requires_reauth" | "is_plan_paused" | "suspended">;
const conn = (id: string, extra: Partial<Conn> = {}): Conn => ({ id, token_status: "valid", ...extra });

function seed(prefs: Record<string, unknown>) {
  localStorage.setItem(
    STORAGE_KEY,
    JSON.stringify({
      version: CURRENT_VERSION,
      selectedMode: { slug: "auto", name: "Auto" },
      selectedPostType: null,
      selectedLength: null,
      selectedModel: null,
      selectedLanguages: [],
      ...prefs,
    }),
  );
}

/** The Studio start page's wiring: ids plus the automatic pick from the same list. */
function mountWithConnectors(connectors: Conn[] | null) {
  function Wrapper({ children }: { children: ReactNode }) {
    return (
      <ReferenceDataContext.Provider value={makeReferenceValue({ data: makeReferenceData() })}>
        {children}
      </ReferenceDataContext.Provider>
    );
  }
  return renderHook(
    ({ list }: { list: Conn[] | null }) =>
      useChatInputState({ connectionIds: list?.map((c) => c.id) ?? null, autoConnectionId: autoPickConnectionId(list) }),
    { wrapper: Wrapper, initialProps: { list: connectors } },
  );
}

const initialised = (view: { result: { current: ReturnType<typeof useChatInputState> } }) =>
  waitFor(() => expect(view.result.current.state.selectedMode).not.toBeNull());
const stored = () =>
  readStorage<{ selectedConnectionId?: string | null; noAccountChosen?: boolean }>(STORAGE_KEY);

beforeEach(() => {
  localStorage.clear();
});

describe("autoPickConnectionId", () => {
  it("takes the first account that can post, in list order", () => {
    expect(autoPickConnectionId([conn("x"), conn("bsky")])).toBe("x");
  });

  it("skips one needing a reconnect, paused or suspended by the plan", () => {
    expect(autoPickConnectionId([
      conn("expired", { token_status: "expired" }),
      conn("oauth1", { requires_reauth: true }),
      conn("paused", { is_plan_paused: true }),
      conn("suspended", { suspended: true }),
      conn("ok"),
    ])).toBe("ok");
  });

  it("is null with no usable account or no list", () => {
    expect(autoPickConnectionId([conn("revoked", { token_status: "revoked" })])).toBeNull();
    expect(autoPickConnectionId([])).toBeNull();
    expect(autoPickConnectionId(null)).toBeNull();
  });
});

describe("automatic account", () => {
  it("picks the first usable account once the connections are known, and stores it", async () => {
    const view = mountWithConnectors(null);
    await initialised(view);
    expect(view.result.current.state.selectedConnectionId).toBeNull();

    view.rerender({ list: [conn("x"), conn("bsky")] });

    await waitFor(() => expect(view.result.current.state.selectedConnectionIds).toEqual(["x"]));
    await waitFor(() => expect(stored()?.selectedConnectionId).toBe("x"));
  });

  it("skips a first account that needs a reconnect", async () => {
    const view = mountWithConnectors([conn("x", { token_status: "refresh_failed" }), conn("bsky")]);
    await initialised(view);

    await waitFor(() => expect(view.result.current.state.selectedConnectionIds).toEqual(["bsky"]));
  });

  it("treats a stored null without the 'none' mark as nothing stored (older blobs)", async () => {
    seed({ selectedConnectionId: null });
    const view = mountWithConnectors([conn("x")]);
    await initialised(view);

    await waitFor(() => expect(view.result.current.state.selectedConnectionId).toBe("x"));
  });

  it("restores the stored account rather than the automatic one", async () => {
    seed({ selectedConnectionId: "bsky", extraConnectionIds: [] });
    const view = mountWithConnectors([conn("x"), conn("bsky")]);
    await initialised(view);

    await waitFor(() => expect(view.result.current.state.selectedConnectionId).toBe("bsky"));
    expect(view.result.current.state.selectedConnectionIds).toEqual(["bsky"]);
  });

  it("falls back to the automatic account when the stored one is gone", async () => {
    seed({ selectedConnectionId: "deleted" });
    const view = mountWithConnectors([conn("x")]);
    await initialised(view);

    await waitFor(() => expect(view.result.current.state.selectedConnectionId).toBe("x"));
  });

  it("lets the next stored account lead when the main one is gone (a network closed to the user)", async () => {
    seed({ selectedConnectionId: "ig", extraConnectionIds: ["fb", "bsky", "x"] });
    // The page lists only accounts on a network the user may use: no ig, no fb.
    const view = mountWithConnectors([conn("x"), conn("bsky")]);
    await initialised(view);

    await waitFor(() => expect(view.result.current.state.selectedConnectionIds).toEqual(["bsky", "x"]));
    await waitFor(() => expect(stored()?.selectedConnectionId).toBe("bsky"));
  });

  it("drops a session's account that left the list, the next of its accounts leading", async () => {
    const view = mountWithConnectors([conn("ig"), conn("x"), conn("bsky")]);
    await initialised(view);
    act(() => view.result.current.actions.syncFromSession({ socialConnectionIds: ["ig", "bsky"] } as never));
    expect(view.result.current.state.selectedConnectionIds).toEqual(["ig", "bsky"]);

    // The catalog arrived without Instagram (a demoted reviewer).
    view.rerender({ list: [conn("x"), conn("bsky")] });
    expect(view.result.current.state.selectedConnectionIds).toEqual(["bsky"]);

    // A session whose only account left writes for none: the user picks.
    act(() => view.result.current.actions.syncFromSession({ socialConnectionIds: ["ig"] } as never));
    expect(view.result.current.state.selectedConnectionIds).toEqual([]);
  });

  it("keeps an explicit 'none', across a remount too", async () => {
    const view = mountWithConnectors([conn("x"), conn("bsky")]);
    await initialised(view);
    await waitFor(() => expect(view.result.current.state.selectedConnectionId).toBe("x"));

    act(() => view.result.current.actions.setSelectedConnectionIds([]));
    expect(view.result.current.state.selectedConnectionIds).toEqual([]);
    // A later render (the list reloaded) does not pick again.
    view.rerender({ list: [conn("x"), conn("bsky")] });
    expect(view.result.current.state.selectedConnectionId).toBeNull();
    await waitFor(() => expect(stored()?.noAccountChosen).toBe(true));
    view.unmount();

    const next = mountWithConnectors([conn("x"), conn("bsky")]);
    await initialised(next);
    expect(next.result.current.state.selectedConnectionId).toBeNull();
  });

  it("keeps an explicit choice of another account", async () => {
    const view = mountWithConnectors([conn("x"), conn("bsky")]);
    await initialised(view);
    await waitFor(() => expect(view.result.current.state.selectedConnectionId).toBe("x"));

    act(() => view.result.current.actions.setSelectedConnectionIds(["bsky"]));
    view.rerender({ list: [conn("x"), conn("bsky")] });

    expect(view.result.current.state.selectedConnectionIds).toEqual(["bsky"]);
    await waitFor(() => expect(stored()?.selectedConnectionId).toBe("bsky"));
  });

  it("keeps the accounts through a reset that asks to, and re-picks on a full reset", async () => {
    const view = mountWithConnectors([conn("x"), conn("bsky")]);
    await initialised(view);
    act(() => view.result.current.actions.setSelectedConnectionIds([]));

    act(() => view.result.current.actions.resetToDefaults({ keepAccounts: true }));
    expect(view.result.current.state.selectedConnectionId).toBeNull();

    act(() => view.result.current.actions.resetToDefaults());
    await waitFor(() => expect(view.result.current.state.selectedConnectionId).toBe("x"));
  });

  it("lets a session's own accounts win, and a session with none stays empty", async () => {
    const view = mountWithConnectors([conn("x"), conn("bsky")]);
    await initialised(view);

    act(() => view.result.current.actions.syncFromSession({ socialConnectionIds: ["bsky"] } as never));
    expect(view.result.current.state.selectedConnectionIds).toEqual(["bsky"]);

    act(() => view.result.current.actions.syncFromSession({ socialConnectionIds: [], socialConnectionId: null } as never));
    view.rerender({ list: [conn("x"), conn("bsky")] });
    expect(view.result.current.state.selectedConnectionIds).toEqual([]);
  });

  it("never picks on a composer that does not know the connections", async () => {
    function Wrapper({ children }: { children: ReactNode }) {
      return (
        <ReferenceDataContext.Provider value={makeReferenceValue({ data: makeReferenceData() })}>
          {children}
        </ReferenceDataContext.Provider>
      );
    }
    const view = renderHook(() => useChatInputState({ autoConnectionId: "x" }), { wrapper: Wrapper });
    await initialised(view);

    expect(view.result.current.state.selectedConnectionId).toBeNull();
  });
});
