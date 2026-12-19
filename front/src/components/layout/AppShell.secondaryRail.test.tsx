/**
 * The shell's secondary-rail slot: a panel portaled into it sits inside the
 * page card, under its bar and before <main> (DOM and tab order bar → panel →
 * page); leaving empties it.
 */
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { AuthContext } from "@/contexts/AuthContext";
import { makeUser } from "@/test/factories/user";
import { renderWithProviders, screen, userEvent } from "@/test/render";
import { makeAuthValue } from "@/test/render/providers";

import { AppShell } from "./AppShell";
import { SecondaryRail } from "./SecondaryRail";

vi.mock("@/components/layout/AppSidebar", () => ({
  AppSidebar: () => <nav data-testid="app-sidebar" />,
}));
vi.mock("@/components/layout/topbar/TopBarFrame", () => ({
  TopBarFrame: () => <div data-testid="app-header" />,
}));
vi.mock("@/components/billing/BillingStatusBanners", () => ({
  BillingStatusBanners: () => null,
}));

function Page() {
  const [shown, setShown] = useState(true);
  return (
    <>
      {shown && (
        <SecondaryRail>
          <aside data-testid="panel" />
        </SecondaryRail>
      )}
      <button type="button" onClick={() => setShown(false)}>leave</button>
    </>
  );
}

function renderShell() {
  return renderWithProviders(
    <AuthContext.Provider value={makeAuthValue({ user: makeUser() })}>
      <AppShell fullBleed>
        <Page />
      </AppShell>
    </AuthContext.Provider>,
  );
}

describe("AppShell secondary rail", () => {
  it("puts the panel inside the card, under its bar and before the page", () => {
    renderShell();
    const card = screen.getByTestId("app-card");
    const order = [...card.querySelectorAll("[data-testid]")].map((el) => el.getAttribute("data-testid"));
    expect(order.indexOf("app-header")).toBeLessThan(order.indexOf("panel"));
    expect(screen.getByTestId("secondary-rail-slot")).toContainElement(screen.getByTestId("panel"));
    expect(screen.getByTestId("secondary-rail-slot").compareDocumentPosition(document.getElementById("main-content")!))
      .toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });

  it("leaves the slot empty when the panel leaves, and the column keeps the rail's offset", async () => {
    renderShell();
    await userEvent.click(screen.getByRole("button", { name: "leave" }));
    expect(screen.queryByTestId("panel")).not.toBeInTheDocument();
    expect(screen.getByTestId("secondary-rail-slot")).toBeEmptyDOMElement();
    expect(screen.getByTestId("app-column")).toHaveClass("md:ml-[92px]");
  });
});
