/**
 * A copy people run themselves, not linked to Postory Cloud: the networks it has no app for are greyed in
 * Settings → Channels and in the picker, and lead to Settings → Postory Cloud; with no offer, nothing.
 */
import { afterEach, expect, it, vi } from "vitest";

import { AddChannelDialog } from "@/components/connectors/AddChannelDialog";
import { setNetworksCatalog } from "@/lib/networkLimits";
import { networksCatalog } from "@/test/factories/networks";
import { renderWithProviders, screen } from "@/test/render";

import { CloudOfferCards, NETWORK_APPS_DOCS } from "./CloudOfferCards";

const edition = vi.hoisted(() => ({ ownApps: true }));
vi.mock("@/edition/networkApps", () => ({
  get OWN_NETWORK_APPS() {
    return edition.ownApps;
  },
}));

const OFFER = { networks: ["x", "linkedin"], trial_days: 7, settings_url: "http://localhost:8090/settings/cloud" };

afterEach(() => {
  setNetworksCatalog(null);
  edition.ownApps = true;
});

it("greys each offered network with the way and the trial, leading to Settings → Postory Cloud", () => {
  setNetworksCatalog({ ...networksCatalog(), cloud_offer: OFFER });
  renderWithProviders(<CloudOfferCards />);
  const x = screen.getByTestId("cloud-offer-x");
  expect(x).toHaveAttribute("href", "/settings/cloud");
  expect(x).toHaveTextContent("X");
  expect(x).toHaveTextContent("Connect through Postory Cloud");
  expect(x).toHaveTextContent("7 days free");
  expect(screen.getByTestId("cloud-offer-linkedin")).toBeInTheDocument();
});

it("says no trial the cloud did not name, and shows nothing with no offer", () => {
  setNetworksCatalog({ ...networksCatalog(), cloud_offer: { ...OFFER, trial_days: null } });
  const view = renderWithProviders(<CloudOfferCards />);
  expect(screen.getByTestId("cloud-offer-x")).not.toHaveTextContent("free");
  view.unmount();

  setNetworksCatalog(networksCatalog());
  renderWithProviders(<CloudOfferCards />);
  expect(screen.queryByTestId("cloud-offer")).toBeNull();
});

it("the picker lists them greyed after the networks it connects", () => {
  setNetworksCatalog({ ...networksCatalog(), cloud_offer: OFFER });
  const onOpenChange = vi.fn();
  renderWithProviders(<AddChannelDialog open onOpenChange={onOpenChange} keys={["bluesky"]} onPick={vi.fn()} />);
  expect(screen.getByTestId("add-account-bluesky")).toBeInTheDocument();
  expect(screen.getByTestId("add-account-cloud-x")).toHaveAttribute("href", "/settings/cloud");
});

it("on a server people run themselves, says other networks connect with its own app keys, with or without an offer", () => {
  setNetworksCatalog({ ...networksCatalog(), cloud_offer: OFFER });
  const view = renderWithProviders(<CloudOfferCards />);
  const note = screen.getByTestId("own-network-apps");
  expect(note).toHaveTextContent(".env");
  expect(note.querySelector("a")).toHaveAttribute("href", NETWORK_APPS_DOCS);
  view.unmount();

  setNetworksCatalog(networksCatalog());
  const bare = renderWithProviders(<CloudOfferCards />);
  expect(screen.getByTestId("own-network-apps")).toBeInTheDocument();
  bare.unmount();

  renderWithProviders(<AddChannelDialog open onOpenChange={vi.fn()} keys={["bluesky"]} onPick={vi.fn()} />);
  expect(screen.getByTestId("own-network-apps")).toBeInTheDocument();
});

it("on Postory Cloud, where our apps connect every network, says nothing of keys", () => {
  edition.ownApps = false;
  setNetworksCatalog(networksCatalog());
  renderWithProviders(<AddChannelDialog open onOpenChange={vi.fn()} keys={["bluesky"]} onPick={vi.fn()} />);
  expect(screen.queryByTestId("own-network-apps")).toBeNull();
});
