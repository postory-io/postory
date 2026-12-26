/**
 * `useCalendarPageState` owns the two pieces of calendar state a user notices when
 * they break: which tab opens, and which account the whole calendar is filtered to.
 * Both are persisted, so a bad reconciliation is not a one-render glitch — it
 * rewrites the user's saved choice.
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { connectorHandlers } from "@/test/msw/handlers";
import { server } from "@/test/msw/server";
import { serverError } from "@/test/factories/errors";
import { makeXConnector } from "@/test/factories/connectors";
import { failingLocalStorage, seedStorage } from "@/test/fakes/storage";
import { mockRouter, setSearchParams } from "@/test/setup";
import { STORAGE_KEYS } from "@/lib/storageKeys";
import { api } from "@/test/msw/base";
import { http } from "msw";

import { useCalendarPageState } from "./useCalendarPageState";

const VIEW_KEY = STORAGE_KEYS.calendarView;
const MODE_KEY = STORAGE_KEYS.calendarMode;
const FILTER_KEY = STORAGE_KEYS.calendarSelectedConnection;

async function renderCalendarState() {
  const view = renderHook(() => useCalendarPageState());
  await waitFor(() => expect(view.result.current.connectorsLoading).toBe(false), {
    timeout: 10_000,
  });
  return view;
}

describe("useCalendarPageState — which tab opens", () => {
  it("lets an explicit ?view= win over the remembered tab, so a deep link lands where it points", async () => {
    seedStorage({ [VIEW_KEY]: "month" });
    setSearchParams({ view: "week" });

    const { result } = await renderCalendarState();

    expect(result.current.view).toBe("week");
  });

  it("restores the remembered tab when the URL carries no ?view=", async () => {
    seedStorage({ [VIEW_KEY]: "month" });

    const { result } = await renderCalendarState();

    await waitFor(() => expect(result.current.view).toBe("month"));
  });

  it("keeps a remembered Day: the Week default is only for a first visit", async () => {
    seedStorage({ [VIEW_KEY]: "day" });

    const { result } = await renderCalendarState();

    expect(result.current.view).toBe("day");
  });

  it('opens Week on a first visit with nothing remembered', async () => {
    const { result } = await renderCalendarState();

    expect(result.current.view).toBe("week");
    expect(result.current.mode).toBe("calendar");
    expect(result.current.calendarView).toBe("week");
  });

  it("opens a Today an older build remembered (the retired agenda) as the Day view, and rewrites it", async () => {
    seedStorage({ [VIEW_KEY]: "today" });
    const { result } = await renderCalendarState();
    expect(result.current.view).toBe("day");
    expect(result.current.calendarView).toBe("day");
    await waitFor(() => expect(localStorage.getItem(VIEW_KEY)).toBe("day"));
  });

  it("opens an old ?view=today link as the Day view, under the Day's own URL", async () => {
    const replaceState = vi.spyOn(window.history, "replaceState").mockImplementation(() => {});
    setSearchParams({ view: "today" });

    const { result } = await renderCalendarState();

    expect(result.current.view).toBe("day");
    expect(result.current.mode).toBe("calendar");
    expect(replaceState).toHaveBeenCalledWith(null, "", "/calendar?view=day");
  });

  it("opens an old ?view=history link on the list's Published tab", async () => {
    const replaceState = vi.spyOn(window.history, "replaceState").mockImplementation(() => {});
    setSearchParams({ view: "history" });

    const { result } = await renderCalendarState();

    expect(result.current.view).toBe("posts");
    expect(result.current.mode).toBe("list");
    expect(replaceState).toHaveBeenCalledWith(null, "", "/calendar?view=list&status=published");
  });

  it("remembers the list mode for a paramless visit, and the calendar tab for the toggle", async () => {
    setSearchParams({ view: "month" });
    const { result, rerender } = await renderCalendarState();
    await waitFor(() => expect(localStorage.getItem(VIEW_KEY)).toBe("month"));

    setSearchParams({ view: "list" });
    rerender();
    expect(result.current.mode).toBe("list");
    // The toggle's Calendar half goes back to the tab the user left.
    expect(result.current.calendarView).toBe("month");
    await waitFor(() => expect(localStorage.getItem(MODE_KEY)).toBe("list"));
    expect(localStorage.getItem(VIEW_KEY)).toBe("month");

    setSearchParams({});
    const next = await renderCalendarState();
    expect(next.result.current.view).toBe("posts");
  });

  it("forgets the list mode once a calendar view is opened", async () => {
    seedStorage({ [MODE_KEY]: "list", [VIEW_KEY]: "day" });
    setSearchParams({ view: "week" });

    const { result } = await renderCalendarState();

    expect(result.current.view).toBe("week");
    await waitFor(() => expect(localStorage.getItem(MODE_KEY)).toBeNull());
  });

  it("opens a day deep link (?date=) in the calendar even when the list was last", async () => {
    seedStorage({ [MODE_KEY]: "list", [VIEW_KEY]: "month" });
    setSearchParams({ date: "2026-11-20" });

    const { result } = await renderCalendarState();

    expect(result.current.mode).toBe("calendar");
    expect(result.current.deepLinkDate).toBe("2026-11-20");
  });

  it("opens a date deep link in the view it names (?view=week&date=), Day when it names none or Day", async () => {
    seedStorage({ [VIEW_KEY]: "month" });
    for (const [params, opens] of [
      [{ view: "week", date: "2026-11-24" }, "week"],
      [{ view: "month", date: "2026-11-24" }, "month"],
      [{ view: "day", date: "2026-11-24" }, "day"],
      [{ date: "2026-11-24" }, "day"],
      // The list is no calendar view: its date link opens Day.
      [{ view: "list", date: "2026-11-24" }, "day"],
    ] as const) {
      setSearchParams(params);
      const { result, unmount } = await renderCalendarState();
      expect(result.current.deepLinkDate).toBe("2026-11-24");
      expect(result.current.deepLinkView).toBe(opens);
      unmount();
    }
  });

  it("reads a remembered retired List view (agenda) as the list mode", async () => {
    seedStorage({ [VIEW_KEY]: "agenda" });

    const { result } = await renderCalendarState();

    expect(result.current.view).toBe("posts");
    expect(result.current.calendarView).toBe("week");
    expect(localStorage.getItem(MODE_KEY)).toBe("list");
    expect(localStorage.getItem(VIEW_KEY)).toBeNull();
  });

  it("opens the default week for a retired Your plan link (?view=plan)", async () => {
    setSearchParams({ view: "plan" });

    const { result } = await renderCalendarState();

    expect(result.current.view).toBe("week");
  });
});

describe("useCalendarPageState — navigation", () => {
  afterEach(() => window.history.replaceState(null, "", "/"));

  it("updates the URL natively, without an App Router transition, when switching views", async () => {
    const pushState = vi
      .spyOn(window.history, "pushState")
      .mockImplementation(() => {});
    const { result } = await renderCalendarState();

    act(() => result.current.setView("posts"));

    expect(pushState).toHaveBeenCalledWith(null, "", "/calendar?view=list");
    expect(mockRouter.push).not.toHaveBeenCalled();
  });

  it("writes the remembered list mode into a bare /calendar address, adding no history entry", async () => {
    const replaceState = vi.spyOn(window.history, "replaceState").mockImplementation(() => {});
    const pushState = vi.spyOn(window.history, "pushState").mockImplementation(() => {});
    seedStorage({ [MODE_KEY]: "list" });
    setSearchParams({ q: "launch" });

    const { result } = await renderCalendarState();

    expect(result.current.view).toBe("posts");
    expect(replaceState).toHaveBeenCalledWith(null, "", "/calendar?view=list&q=launch");
    expect(pushState).not.toHaveBeenCalled();
  });

  it("writes the remembered calendar view into an address whose ?view= is unknown, keeping its other params", async () => {
    const replaceState = vi.spyOn(window.history, "replaceState").mockImplementation(() => {});
    seedStorage({ [VIEW_KEY]: "month" });
    setSearchParams({ view: "bogus", labels: "a,b" });

    await renderCalendarState();

    expect(replaceState).toHaveBeenCalledWith(null, "", "/calendar?view=month&labels=a%2Cb");
  });

  it("leaves a day deep link's address to the board, so ?date= still opens its day", async () => {
    const replaceState = vi.spyOn(window.history, "replaceState").mockImplementation(() => {});
    seedStorage({ [MODE_KEY]: "list" });
    setSearchParams({ date: "2026-11-20" });

    const { result } = await renderCalendarState();

    expect(result.current.deepLinkDate).toBe("2026-11-20");
    expect(replaceState).not.toHaveBeenCalled();
  });

  it("leaves an explicit ?view= address as it is", async () => {
    const replaceState = vi.spyOn(window.history, "replaceState").mockImplementation(() => {});
    setSearchParams({ view: "week" });

    await renderCalendarState();

    expect(replaceState).not.toHaveBeenCalled();
  });

  it("keeps the address's ?date= across a calendar view switch, so a reload stays on the period (F7)", async () => {
    window.history.replaceState(null, "", "/calendar?view=week&date=2026-12-09");
    const pushState = vi.spyOn(window.history, "pushState").mockImplementation(() => {});
    setSearchParams({ view: "week", date: "2026-12-09" });
    const { result } = await renderCalendarState();

    act(() => result.current.setView("month"));
    expect(pushState).toHaveBeenLastCalledWith(null, "", "/calendar?view=month&date=2026-12-09");

    // The list shows no period: it leaves the date behind.
    act(() => result.current.setView("posts"));
    expect(pushState).toHaveBeenLastCalledWith(null, "", "/calendar?view=list");
    expect(mockRouter.push).not.toHaveBeenCalled();
  });

  it("writes the shown period's day into ?date= by replaceState, keeping every other param, and drops it for today", async () => {
    window.history.replaceState(null, "", "/calendar?view=week&labels=a");
    const replaceState = vi.spyOn(window.history, "replaceState");
    setSearchParams({ view: "week", labels: "a" });
    const { result } = await renderCalendarState();
    replaceState.mockClear();

    act(() => result.current.setPeriodDate("2026-12-09"));
    expect(replaceState).toHaveBeenLastCalledWith(null, "", "/calendar?view=week&labels=a&date=2026-12-09");

    // The same day again writes nothing.
    replaceState.mockClear();
    act(() => result.current.setPeriodDate("2026-12-09"));
    expect(replaceState).not.toHaveBeenCalled();

    act(() => result.current.setPeriodDate(null));
    expect(replaceState).toHaveBeenLastCalledWith(null, "", "/calendar?view=week&labels=a");
    expect(mockRouter.replace).not.toHaveBeenCalled();
  });
});

describe("useCalendarPageState — connector filter reconciliation", () => {
  it("leaves the saved filter alone when the connector fetch fails, instead of reading it as 'no accounts'", async () => {
    seedStorage({ [FILTER_KEY]: "conn-1" });
    server.use(http.get(api("/api/accounts"), () => serverError()));

    const { result } = await renderCalendarState();

    expect(result.current.filterConnectionId).toBe("conn-1");
    expect(localStorage.getItem(FILTER_KEY)).toBe("conn-1");
    await expect(result.current.refreshConnectors()).resolves.toBeNull();
  });

  // A failed read looked like "no channels" for the rest of the visit.
  it("says the read failed until one succeeds, and checks the saved filter then", async () => {
    seedStorage({ [FILTER_KEY]: "gone" });
    server.use(http.get(api("/api/accounts"), () => serverError()));
    const { result } = await renderCalendarState();
    expect(result.current.connectorsError).toBe(true);
    expect(result.current.connectors).toEqual([]);
    expect(result.current.filterConnectionId).toBe("gone");

    server.use(...connectorHandlers([makeXConnector({ id: "conn-1" }), makeXConnector({ id: "conn-2" })]));
    await act(async () => { await result.current.refreshConnectors(); });
    expect(result.current.connectorsError).toBe(false);
    expect(result.current.connectors.map((c) => c.id)).toEqual(["conn-1", "conn-2"]);
    expect(result.current.filterConnectionId).toBeNull();
    expect(localStorage.getItem(FILTER_KEY)).toBeNull();
  });

  it("keeps the accounts it has when a later read fails", async () => {
    server.use(...connectorHandlers([makeXConnector({ id: "conn-1" })]));
    const { result } = await renderCalendarState();
    expect(result.current.connectorsError).toBe(false);
    server.use(http.get(api("/api/accounts"), () => serverError()));
    await act(async () => { await result.current.refreshConnectors(); });
    expect(result.current.connectorsError).toBe(true);
    expect(result.current.connectors.map((c) => c.id)).toEqual(["conn-1"]);
  });

  it("clears a saved filter whose account no longer exists", async () => {
    seedStorage({ [FILTER_KEY]: "gone" });
    server.use(...connectorHandlers([makeXConnector({ id: "conn-1" })]));

    const { result } = await renderCalendarState();

    await waitFor(() => expect(result.current.filterConnectionId).toBeNull());
    expect(localStorage.getItem(FILTER_KEY)).toBeNull();
  });

  it('reads an older build\'s "none" filter (no account) as All channels, and drops it', async () => {
    seedStorage({ [FILTER_KEY]: "none" });
    server.use(
      ...connectorHandlers([makeXConnector({ id: "conn-1" }), makeXConnector({ id: "conn-2" })]),
    );

    const { result } = await renderCalendarState();

    expect(result.current.filterConnectionId).toBeNull();
    expect(localStorage.getItem(FILTER_KEY)).toBeNull();
  });

  it("a filter on the only account is All channels: an empty calendar blames no filter", async () => {
    seedStorage({ [FILTER_KEY]: "only-one" });
    server.use(...connectorHandlers([makeXConnector({ id: "only-one" })]));

    const { result } = await renderCalendarState();

    await waitFor(() => expect(result.current.filterConnectionId).toBeNull());
    expect(localStorage.getItem(FILTER_KEY)).toBeNull();
  });

  it("persists an explicit selection", async () => {
    server.use(...connectorHandlers([makeXConnector({ id: "conn-1" })]));
    const { result } = await renderCalendarState();

    act(() => result.current.handleSelectConnector("conn-1"));

    expect(result.current.filterConnectionId).toBe("conn-1");
    expect(localStorage.getItem(FILTER_KEY)).toBe("conn-1");
  });
});

describe("useCalendarPageState — reload key", () => {
  it("increments the reload key on demand for the upcoming pane", async () => {
    const { result } = await renderCalendarState();
    const before = result.current.upcomingReloadKey;

    act(() => result.current.bumpUpcoming());

    expect(result.current.upcomingReloadKey).toBe(before + 1);
  });
});

describe("useCalendarPageState — no wasted first request wave", () => {
  it("exposes the persisted filter and tab on the FIRST render, so every scope-keyed fetch fires once", async () => {
    seedStorage({ [FILTER_KEY]: "conn-1", [VIEW_KEY]: "month" });
    server.use(...connectorHandlers([makeXConnector({ id: "conn-1" })]));

    const seen: Array<{ filter: string | null; view: string }> = [];
    const { result } = renderHook(() => {
      const s = useCalendarPageState();
      seen.push({ filter: s.filterConnectionId, view: s.view });
      return s;
    });
    await waitFor(() => expect(result.current.connectorsLoading).toBe(false), { timeout: 10_000 });

    // Render 1 already carries the real scope — no "all accounts / today" wave to discard.
    expect(seen[0]).toEqual({ filter: "conn-1", view: "month" });
  });

  it("ignores a persisted view that is not a real tab, even now that it is read during render", async () => {
    seedStorage({ [VIEW_KEY]: "history" });

    const { result } = await renderCalendarState();

    expect(result.current.view).toBe("week");
  });
});

describe("useCalendarPageState — hostile storage", () => {
  it("still renders with defaults when localStorage throws on access (in-app browser)", async () => {
    const storage = failingLocalStorage("throw-on-access");
    try {
      const { result } = await renderCalendarState();

      expect(result.current.view).toBe("week");
      expect(result.current.filterConnectionId).toBeNull();
    } finally {
      storage.restore();
    }
  });
});
