/**
 * The period the address names: a reload on a later week,
 * month or day stays on it — the board opens on ?date= and keeps it in the
 * address as ‹ › and Today move — and a reminder's /calendar?date= still
 * opens its day. The page state is the real one; the board's heavy children
 * are stand-ins showing the date the board holds.
 */
import { act, render, screen, waitFor } from "@testing-library/react";
import { format } from "date-fns";
import { IntlProvider } from "react-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import { setSearchParams } from "@/test/setup";
import { shiftCalendarPeriod } from "@/components/calendar/calendarPeriodNavigation";

import { CalendarBoard } from "./CalendarBoard";
import { useCalendarPageState } from "./useCalendarPageState";

vi.mock("@/contexts/CalendarGateContext", () => ({
  useCalendarGate: () => ({ locked: false, blockWrite: () => false, blockDraft: () => false }),
}));
vi.mock("@/services/scheduled-posts", () => ({ listScheduledPosts: async () => ({ total: 0 }) }));
vi.mock("@/components/calendar/CalendarViews", () => ({
  CalendarViews: ({ currentDate }: { currentDate: Date }) => (
    <div data-testid="shown">{format(currentDate, "yyyy-MM-dd")}</div>
  ),
}));
vi.mock("./CalendarHeader", () => ({
  CalendarHeader: ({
    view,
    currentDate,
    onCurrentDateChange,
  }: {
    view: "day" | "week" | "month";
    currentDate: Date;
    onCurrentDateChange: (d: Date) => void;
  }) => (
    <>
      <button onClick={() => onCurrentDateChange(shiftCalendarPeriod(currentDate, view, 1))}>next</button>
      <button onClick={() => onCurrentDateChange(new Date())}>today</button>
    </>
  ),
}));
vi.mock("./CalendarPostModals", () => ({ CalendarPostModals: () => null }));
vi.mock("./useCalendarPostComposer", () => ({ useCalendarPostComposer: () => ({}) }));
vi.mock("./useGatedOpeners", () => ({
  useGatedOpeners: () => ({ connectModalOpen: false, setConnectModalOpen: () => {} }),
}));
vi.mock("@/components/connectors/ConnectAccountsModal", () => ({ ConnectAccountsModal: () => null }));
vi.mock("@/components/calendar/ConnectTelegramBanner", () => ({ ConnectTelegramBanner: () => null }));
vi.mock("@/components/calendar/AddFab", () => ({ AddFab: () => null }));

function Page() {
  const state = useCalendarPageState();
  return <CalendarBoard state={state} modeToggle={null} />;
}

/** Open /calendar?<query> as a reload does: the address and the params the page reads. */
function openAt(query: string) {
  window.history.replaceState(null, "", `/calendar?${query}`);
  setSearchParams(query);
  return render(
    <IntlProvider locale="en" messages={{}} onError={() => {}}>
      <Page />
    </IntlProvider>
  );
}

const address = () => new URLSearchParams(window.location.search);

describe("CalendarBoard — the period in the address", () => {
  afterEach(() => window.history.replaceState(null, "", "/"));

  it.each(["week", "month", "day"])("opens a reloaded ?view=%s&date= on that day and keeps it in the address", async (view) => {
    openAt(`view=${view}&date=2030-01-09`);

    expect(screen.getByTestId("shown")).toHaveTextContent("2030-01-09");
    await waitFor(() => expect(address().get("view")).toBe(view));
    expect(address().get("date")).toBe("2030-01-09");
  });

  it("writes each step of › into ?date=, and Today drops it", async () => {
    openAt("view=week&date=2030-01-09");
    const before = window.history.length;

    act(() => screen.getByText("next").click());
    expect(screen.getByTestId("shown")).toHaveTextContent("2030-01-16");
    await waitFor(() => expect(address().get("date")).toBe("2030-01-16"));
    expect(address().get("view")).toBe("week");

    act(() => screen.getByText("today").click());
    await waitFor(() => expect(address().get("date")).toBeNull());
    expect(address().get("view")).toBe("week");
    // Steps replace the address: none is a place Back returns to.
    expect(window.history.length).toBe(before);
  });

  it("opens a reminder's /calendar?date= in Day, naming it in the address with the date kept", async () => {
    const before = window.history.length;
    openAt("date=2030-01-09");

    expect(screen.getByTestId("shown")).toHaveTextContent("2030-01-09");
    await waitFor(() => expect(address().get("view")).toBe("day"));
    expect(address().get("date")).toBe("2030-01-09");
    expect(window.history.length).toBe(before);
  });

  it("shows the period a Back / Forward entry names", async () => {
    openAt("view=month&date=2030-03-11");
    await waitFor(() => expect(address().get("date")).toBe("2030-03-11"));

    act(() => {
      window.history.replaceState(null, "", "/calendar?view=week&date=2030-01-09");
      window.dispatchEvent(new PopStateEvent("popstate"));
    });
    expect(screen.getByTestId("shown")).toHaveTextContent("2030-01-09");
  });

  it("drops a ?date= that is no real day and opens today", async () => {
    openAt("view=week&date=2030-02-31");

    expect(screen.getByTestId("shown")).toHaveTextContent(format(new Date(), "yyyy-MM-dd"));
    await waitFor(() => expect(address().get("date")).toBeNull());
  });
});
