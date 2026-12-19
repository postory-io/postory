/**
 * The connect picker offers a network only when it is in the user's own
 * catalog (`GET /api/networks`): a preview network reaches admins and app
 * reviewers only. Instagram and Facebook are public since
 * Meta's App Review: every user's catalog has them.
 */
import { act, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ConnectAccountsModal } from "@/components/connectors/ConnectAccountsModal";
import { setNetworksCatalog } from "@/lib/networkLimits";
import { networksCatalogWithout } from "@/test/factories/networks";
import { renderWithProviders } from "@/test/render";

const META_TILES = ["add-account-instagram", "add-account-instagram_standalone", "add-account-facebook"];

describe("ConnectAccountsModal — tiles by the user's catalog", () => {
  it("a user's catalog shows the public networks and the three Meta tiles, each with its way in", () => {
    renderWithProviders(<ConnectAccountsModal open onOpenChange={() => {}} />);
    for (const key of ["x", "threads", "bluesky", "linkedin"]) {
      expect(screen.getByTestId(`add-account-${key}`)).toBeInTheDocument();
    }
    expect(screen.getByTestId("add-account-instagram")).toHaveTextContent(
      "Instagramvia Facebook",
    );
    expect(screen.getByTestId("add-account-instagram_standalone")).toHaveTextContent(
      "InstagramInstagram login",
    );
    expect(screen.getByTestId("add-account-facebook")).toHaveTextContent(
      "FacebookPages only",
    );
  });

  it("a catalog without a network (one still in preview for this user) offers no tile for it", () => {
    act(() => setNetworksCatalog(networksCatalogWithout("instagram", "facebook")));
    renderWithProviders(<ConnectAccountsModal open onOpenChange={() => {}} />);
    expect(screen.getByTestId("add-account-x")).toBeInTheDocument();
    for (const id of META_TILES) expect(screen.queryByTestId(id)).toBeNull();
  });

  it("`platforms` narrows by network: instagram keeps both of its ways", () => {
    renderWithProviders(<ConnectAccountsModal open onOpenChange={() => {}} platforms={["instagram"]} />);
    expect(screen.getByTestId("add-account-instagram")).toBeInTheDocument();
    expect(screen.getByTestId("add-account-instagram_standalone")).toBeInTheDocument();
    expect(screen.queryByTestId("add-account-facebook")).toBeNull();
    expect(screen.queryByTestId("add-account-x")).toBeNull();
  });
});
