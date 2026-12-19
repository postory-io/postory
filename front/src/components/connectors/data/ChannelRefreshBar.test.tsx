/**
 * The refresh control on the Data page and Analytics: one
 * group, "Last updated {date} at {time}" beside "Refresh now"; the price only
 * in the button's tooltip; no credits → the press opens the buy dialog.
 */
import { describe, expect, it, vi } from "vitest";

import { fireEvent, renderWithProviders, screen } from "@/test/render";

import { ChannelRefreshBar } from "./ChannelRefreshBar";
import type { ChannelRefresh } from "./useChannelRefresh";

const buy = vi.hoisted(() => vi.fn());
vi.mock("@/components/billing/BillingLimitProvider", async () =>
  (await import("@/test/fakes/billing")).billingProviderMock(() => ({ openBuyCredits: buy })));

function refresh(over: Partial<ChannelRefresh> = {}): ChannelRefresh {
  return { running: false, lastCharged: null, problem: null, start: vi.fn(), follow: vi.fn(), ...over };
}

const ago = (ms: number) => new Date(Date.now() - ms).toISOString();
const MIN = 60_000;
const PRICE = /credit|paid|charged/i;

describe("ChannelRefreshBar", () => {
  it("names the exact last update beside Refresh now, and a press starts a refresh", () => {
    const r = refresh();
    renderWithProviders(<ChannelRefreshBar refreshedAt={ago(2 * 60 * MIN)} refresh={r} />);
    expect(screen.getByTestId("channel-refreshed-at")).toHaveTextContent(/^Last updated .+ at \d{1,2}:\d{2}/);
    const button = screen.getByTestId("channel-refresh-button");
    expect(button).toHaveTextContent(/^Refresh now$/);
    // One group: the time and the button share a parent.
    expect(button.closest("div")).toContainElement(screen.getByTestId("channel-refreshed-at"));
    expect(screen.getByTestId("channel-refresh-bar")).not.toHaveTextContent(PRICE);
    fireEvent.click(button);
    expect(r.start).toHaveBeenCalledTimes(1);
  });

  it("stays pressable inside the free hour, with no helper line", () => {
    const r = refresh();
    renderWithProviders(<ChannelRefreshBar refreshedAt={ago(10 * MIN)} refresh={r} />);
    expect(screen.getByTestId("channel-refresh-button")).toBeEnabled();
    expect(screen.getByTestId("channel-refresh-bar").querySelectorAll("p")).toHaveLength(1);
    fireEvent.click(screen.getByTestId("channel-refresh-button"));
    expect(r.start).toHaveBeenCalledTimes(1);
  });


  it("dates held posts by the run that fetched them, else says not updated yet", () => {
    const { unmount } = renderWithProviders(
      <ChannelRefreshBar refreshedAt={null} dataFrom="2026-10-02T09:00:00Z" refresh={refresh()} />,
    );
    expect(screen.getByTestId("channel-refreshed-at")).toHaveTextContent(/^Last updated Oct 2/);
    unmount();
    renderWithProviders(<ChannelRefreshBar refreshedAt={null} refresh={refresh()} />);
    expect(screen.getByTestId("channel-refreshed-at")).toHaveTextContent(/^Not updated yet$/);
  });

  it("shows the spinner while a refresh runs, with no price", () => {
    renderWithProviders(<ChannelRefreshBar refreshedAt={ago(2 * 60 * MIN)} refresh={refresh({ running: true })} />);
    expect(screen.getByTestId("channel-refresh-button")).toHaveTextContent(/^Refreshing…$/);
    expect(screen.getByTestId("channel-refresh-button")).toBeDisabled();
    expect(screen.getByTestId("channel-refresh-bar")).not.toHaveTextContent(PRICE);
  });

  it("keeps Refresh now with no credits, and a press opens the buy-credits dialog", () => {
    for (const props of [{ noCredits: true }, { refresh: refresh({ problem: "no_credits" }) }]) {
      buy.mockClear();
      const r = refresh();
      const { unmount } = renderWithProviders(<ChannelRefreshBar refreshedAt={ago(2 * 60 * MIN)} refresh={r} {...props} />);
      const button = screen.getByTestId("channel-refresh-button");
      expect(button).toHaveTextContent(/^Refresh now$/);
      expect(screen.getByTestId("channel-refresh-bar")).not.toHaveTextContent(PRICE);
      fireEvent.click(button);
      expect(buy).toHaveBeenCalledWith(expect.objectContaining({ neededCredits: 1 }));
      expect(r.start).not.toHaveBeenCalled();
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
      unmount();
    }
  });

  it("disables the button on a read-only account", () => {
    renderWithProviders(<ChannelRefreshBar refreshedAt={null} refresh={refresh()} readOnly />);
    expect(screen.getByTestId("channel-refresh-button")).toBeDisabled();
  });

  it("asks for a reconnect instead of a refresh on a dead token", () => {
    const onReconnect = vi.fn();
    renderWithProviders(
      <ChannelRefreshBar refreshedAt={ago(3 * 24 * 60 * MIN)} refresh={refresh()} needsReconnect onReconnect={onReconnect} />,
    );
    expect(screen.getByTestId("channel-refresh-reconnect-note")).toHaveTextContent(
      /^Reconnect the channel to refresh its data\.$/,
    );
    expect(screen.queryByTestId("channel-refresh-button")).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId("channel-refresh-reconnect"));
    expect(onReconnect).toHaveBeenCalledTimes(1);
  });

  it("says a failure in one short line, never naming a charge", () => {
    renderWithProviders(<ChannelRefreshBar refreshedAt={null} refresh={refresh({ problem: "provider" })} />);
    expect(screen.getByTestId("channel-refresh-problem")).toHaveTextContent(
      /^The network is busy right now\. Try again in a minute\.$/,
    );
  });
});
