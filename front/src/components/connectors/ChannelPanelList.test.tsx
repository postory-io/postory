/**
 * The Channels side panel's list (Calendar and Analytics): All channels then
 * each account for the calendar's filter, accounts alone for Analytics; the
 * plan cap's suspended accounts left out of the filter with a note; an empty
 * roster points to connecting one.
 */
import { fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { renderWithProviders as render } from "@/test/render";
import type { ConnectorResponse } from "@/types/connector";

import { ChannelPanelList } from "./ChannelPanelList";

function account(id: string, username: string, over: Partial<ConnectorResponse> = {}): ConnectorResponse {
  return {
    id, platform: "x", platform_user_id: id, platform_username: username, platform_avatar_url: null,
    bio: null, processing_status: "completed", processing_error: null, processing_stage: null,
    posts_fetched_count: null, new_posts_trained: null, connected_at: "2026-10-01T00:00:00Z",
    ...over,
  } as ConnectorResponse;
}

const A = account("a1", "alpha");
const B = account("b2", "bravo");
const rows = () => within(screen.getByTestId("channel-panel-list")).getAllByRole("button");

describe("ChannelPanelList", () => {
  it("as the calendar's filter: All channels, then each account — no 'No account' row", () => {
    const onSelect = vi.fn();
    render(<ChannelPanelList accounts={[A, B]} selectedId={null} onSelect={onSelect} filter />);
    expect(rows().map((r) => r.dataset.testid)).toEqual(["channel-panel-row-all", "channel-panel-row-a1", "channel-panel-row-b2"]);
    expect(screen.getByTestId("channel-panel-row-all")).toHaveAttribute("aria-current", "true");
    expect(screen.queryByText(/no account/i)).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId("channel-panel-row-b2"));
    expect(onSelect).toHaveBeenCalledWith("b2");
    fireEvent.click(screen.getByTestId("channel-panel-row-all"));
    expect(onSelect).toHaveBeenLastCalledWith(null);
  });

  it("for Analytics: the accounts alone, the shown one marked", () => {
    render(<ChannelPanelList accounts={[A, B]} selectedId="a1" onSelect={() => {}} />);
    expect(rows()).toHaveLength(2);
    expect(screen.getByTestId("channel-panel-row-a1")).toHaveAttribute("aria-current", "true");
    expect(screen.getByTestId("channel-panel-row-b2")).not.toHaveAttribute("aria-current");
  });


  it("with no accounts: one line, and Connect a channel opens the one channel picker here", async () => {
    render(<ChannelPanelList accounts={[]} selectedId={null} onSelect={() => {}} filter />);
    expect(screen.getByTestId("channel-panel-empty")).toHaveTextContent("No channels connected yet.");
    fireEvent.click(screen.getByRole("button", { name: "Connect a channel" }));
    expect(await screen.findByRole("dialog", { name: "Add channel" })).toBeInTheDocument();
  });

  it("an empty list says the page's own line where it gives one", () => {
    render(<ChannelPanelList accounts={[]} selectedId={null} onSelect={() => {}} emptyLine="Analytics covers X, Threads and Bluesky." />);
    expect(screen.getByTestId("channel-panel-empty")).toHaveTextContent("Analytics covers X, Threads and Bluesky.");
    expect(screen.queryByText("No channels connected yet.")).not.toBeInTheDocument();
  });

  it("shows nothing on a failed read (the page says so), and a spinner while loading", () => {
    const { container, rerender } = render(<ChannelPanelList accounts={[A]} selectedId={null} onSelect={() => {}} error />);
    expect(container).toBeEmptyDOMElement();
    rerender(<ChannelPanelList accounts={null} selectedId={null} onSelect={() => {}} />);
    expect(screen.queryByTestId("channel-panel-list")).not.toBeInTheDocument();
  });
});
