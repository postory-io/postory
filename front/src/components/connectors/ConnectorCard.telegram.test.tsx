/** A Telegram chat's tile: named by its title when it has no
 *  public @username, and saying why the bot lost it from the row's reason. */
import { expect, test, vi } from "vitest";

import { renderWithAuth } from "@/test/render/auth";
import { screen } from "@/test/render";
import { makeConnector } from "@/test/factories/connectors";
import type { ConnectorResponse } from "@/types/connector";

import { ConnectorCard } from "./ConnectorCard";

const TELEGRAM = { id: "telegram", name: "Telegram", iconSlug: "telegram" };

function renderCard(overrides: Partial<ConnectorResponse>) {
  const connection = makeConnector({
    platform: "telegram", platform_username: null, platform_display_name: "Weekend planning group", ...overrides,
  });
  return renderWithAuth(
    <ConnectorCard platform={TELEGRAM} connection={connection} onDisconnect={vi.fn()} isDisconnecting={false} />,
  );
}

test("a chat with no @username goes by its title, never the network's name", () => {
  renderCard({});
  expect(screen.getAllByText("Weekend planning group").length).toBeGreaterThan(0);
  expect(screen.queryByText("@Weekend planning group")).not.toBeInTheDocument();
});

test.each([
  ["bot_removed", "Postory's bot was removed from this chat. Reconnect to add it back."],
  ["bot_cannot_post", "Postory's bot can no longer post in this chat. Give it the right to post again."],
] as const)("a lost chat says why: %s", (reason, text) => {
  renderCard({ token_status: "revoked", lost_reason: reason });
  expect(screen.getByText(text)).toBeInTheDocument();
});
