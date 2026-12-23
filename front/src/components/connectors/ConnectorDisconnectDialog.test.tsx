/** What the disconnect dialog says is lost: by what `connector_service/lifecycle.py` deletes, per network. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { setNetworksCatalog } from "@/lib/networkLimits";
import { networksCatalog } from "@/test/factories/networks";
import { renderWithProviders, screen } from "@/test/render";

import { ConnectorDisconnectDialog } from "./ConnectorDisconnectDialog";

const listScheduledPosts = vi.hoisted(() => vi.fn());
vi.mock("@/services/scheduled-posts", async (original) => ({
  ...await original<typeof import("@/services/scheduled-posts")>(),
  listScheduledPosts,
}));

beforeEach(() => {
  setNetworksCatalog(networksCatalog());
  listScheduledPosts.mockReset().mockResolvedValue({ total: 0, items: [] });
});
afterEach(() => setNetworksCatalog(null));

function dialog(platform: string, over: { canReconnect?: boolean; connectionId?: string } = {}) {
  renderWithProviders(
    <ConnectorDisconnectDialog displayName="@me" platform={platform} onDisconnect={vi.fn()} open {...over} />,
  );
  return screen.getByTestId("disconnect-dialog");
}

describe("ConnectorDisconnectDialog", () => {
  it("X: the saved posts and analytics go too, and Reconnect is offered instead", () => {
    const box = dialog("x", { canReconnect: true });
    expect(box).toHaveTextContent("saved posts, comments and analytics history");
    expect(box).toHaveTextContent("It can't be undone.");
    expect(box).toHaveTextContent("Your drafts and everything already published on X stay.");
    expect(box).toHaveTextContent("Reconnect keeps everything.");
  });

  it("a network with no saved posts promises no loss of them", () => {
    const box = dialog("telegram");
    expect(box).toHaveTextContent("the text you wrote only for it in drafts");
    expect(box).not.toHaveTextContent("saved posts");
  });

  it("YouTube keeps what was written for it in drafts, so nothing says it is deleted", () => {
    const box = dialog("youtube");
    expect(box).toHaveTextContent("list of sent posts, posting slots and settings");
    expect(box).not.toHaveTextContent("the text you wrote only for it");
  });

  it("never names Reconnect where the channel has none (paused, held by Postory Cloud)", () => {
    expect(dialog("x")).not.toHaveTextContent("Reconnect");
  });

  it("counts the queued posts it cancels", async () => {
    listScheduledPosts.mockImplementation(async ({ status }: { status: string }) => ({ total: status === "pending" ? 2 : 1, items: [] }));
    dialog("x", { connectionId: "c1" });
    expect(await screen.findByText("3 scheduled deliveries will be cancelled.")).toBeInTheDocument();
  });
});
