/** A channel Postory Cloud holds for this copy: the card says who publishes to it and sends there to manage it. */
import { expect, test, vi } from "vitest";

import { PlatformConnectModal } from "@/components/connectors/PlatformConnectModal";
import { makeConnector } from "@/test/factories/connectors";
import { stubWindowOpen } from "@/test/fakes/browser";
import { screen, userEvent } from "@/test/render";
import { renderWithAuth } from "@/test/render/auth";

import { ConnectorCard } from "./ConnectorCard";

const PAGE = "https://cloud.example.com/settings/channels";

test("a mirrored channel is managed on Postory Cloud, never disconnected here", async () => {
  const { calls } = stubWindowOpen();
  const disconnect = vi.fn();
  renderWithAuth(
    <ConnectorCard
      platform={{ id: "threads", name: "Threads", iconSlug: "threads" }} connection={makeConnector({ platform: "threads", manage_url: PAGE })}
      onDisconnect={disconnect} isDisconnecting={false}
    />,
  );
  expect(screen.getByText("Connected on Postory Cloud, which publishes to it")).toBeInTheDocument();
  expect(screen.queryByTestId("connector-data-link")).toBeNull();
  await userEvent.setup().click(screen.getByTestId("connector-menu"));
  expect(screen.queryByText("Disconnect")).toBeNull();
  await userEvent.setup().click(await screen.findByText("Manage on Postory Cloud"));
  expect(calls[0]?.[0]).toBe(PAGE);
});

test("reconnecting it opens the cloud's page", () => {
  renderWithAuth(<PlatformConnectModal platform="threads" open onOpenChange={vi.fn()} manageUrl={PAGE} />);
  expect(screen.getByTestId("cloud-connect-open")).toHaveAttribute("href", PAGE);
});
