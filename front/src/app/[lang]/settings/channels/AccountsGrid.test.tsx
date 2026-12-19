/**
 * Settings → Channels shows the connected accounts and one way to add a
 * channel — never an empty card per unconnected network.
 * The Add channel picker lists the user's catalog as tiles.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import userEvent from "@testing-library/user-event";

import { setNetworksCatalog } from "@/lib/networkLimits";
import { makeConnector } from "@/test/factories/connectors";
import { networksCatalog } from "@/test/factories/networks";
import { renderWithProviders, screen, within } from "@/test/render";
import type { ConnectorResponse } from "@/types/connector";

import { AccountsGrid } from "./AccountsGrid";
import { AddChannelDialog } from "@/components/connectors/AddChannelDialog";

function grid(connections: ConnectorResponse[], onAdd = vi.fn()) {
  renderWithProviders(
    <AccountsGrid
      connections={connections}
      isLoading={false}
      disconnecting={null}
      retrying={null}
      justCompletedIds={new Set()}
      onConnect={vi.fn()}
      onDisconnect={vi.fn()}
      onRetryAnalysis={vi.fn()}
      onAdd={onAdd}
    />,
  );
}

describe("AccountsGrid", () => {
  beforeEach(() => setNetworksCatalog(networksCatalog()));

  it("shows one empty state with the Add channel action when nothing is connected", async () => {
    const onAdd = vi.fn();
    grid([], onAdd);
    expect(screen.getByTestId("accounts-empty")).toBeVisible();
    expect(screen.queryByTestId("connector-card")).not.toBeInTheDocument();
    await userEvent.click(screen.getByTestId("add-account"));
    expect(onAdd).toHaveBeenCalledOnce();
  });

  it("shows the connected account's card and one Add card, no card for networks not connected", () => {
    grid([makeConnector({ platform: "x" })]);
    const cards = screen.getAllByTestId("connector-card");
    expect(cards.map((card) => card.dataset.platform)).toEqual(["x"]);
    expect(screen.getAllByTestId("add-account")).toHaveLength(1);
    expect(screen.queryByTestId("accounts-empty")).not.toBeInTheDocument();
    expect(screen.queryByText("Connect Threads")).not.toBeInTheDocument();
  });
});

describe("AddChannelDialog", () => {
  it("lists every offered network as a tile and starts the picked one's flow", async () => {
    const onPick = vi.fn();
    const onOpenChange = vi.fn();
    renderWithProviders(
      <AddChannelDialog open onOpenChange={onOpenChange} keys={["x", "mastodon", "telegram"]} onPick={onPick} />,
    );
    const tiles = within(screen.getByTestId("add-account-menu")).getAllByRole("button");
    expect(tiles).toHaveLength(3);
    expect(within(screen.getByTestId("add-account-mastodon")).getByText("Any server")).toBeVisible();
    await userEvent.click(screen.getByTestId("add-account-telegram"));
    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(onPick).toHaveBeenCalledWith("telegram");
  });
});
