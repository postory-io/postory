/**
 * `PageHeader`: the page's title goes to the shell's one bar (its only `<h1>`),
 * the page keeps its actions and what goes under them, and no description or
 * icon is drawn.
 */
import { fireEvent, render, screen, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { MobileSidebarProvider } from "@/contexts/MobileSidebarContext";
import { IntlWrapper } from "@/test/render/providers";

import { PageHeader } from "./PageHeader";
import { TopBarProvider } from "./topbar/TopBarContext";
import { TopBarFrame } from "./topbar/TopBarFrame";

// The real items fetch: stand-ins are enough to see where they render.
vi.mock("./topbar/TopBarNotices", () => ({ TopBarNotices: () => <span data-testid="item-notices" /> }));
vi.mock("@/components/onboarding/OnboardingPopover", () => ({ OnboardingPopover: () => <span data-testid="item-setup" /> }));
vi.mock("@/components/i18n/LanguageSwitcher", () => ({ LanguageSwitcher: () => <span data-testid="item-language" /> }));
vi.mock("@/components/layout/NotificationBell", () => ({ NotificationBell: () => <span data-testid="item-bell" /> }));

const toggleMobile = vi.fn();

function Shell({ children }: { children?: ReactNode }) {
  return (
    <IntlWrapper>
      <MobileSidebarProvider toggleMobile={toggleMobile}>
        <TopBarProvider>
          <TopBarFrame />
          {children}
        </TopBarProvider>
      </MobileSidebarProvider>
    </IntlWrapper>
  );
}

const header = () => screen.getByTestId("page-header");

describe("PageHeader in the shell", () => {
  it("puts the title in the bar as the page's one h1, beside the bar's shared items", () => {
    render(<Shell><PageHeader title="Skills" /></Shell>);
    const bar = screen.getByTestId("app-header");
    const headings = screen.getAllByRole("heading", { level: 1 });
    expect(headings).toHaveLength(1);
    expect(headings[0]).toHaveTextContent(/^Skills$/);
    expect(bar).toContainElement(headings[0]);
    const items = within(screen.getByTestId("app-header-items")).getAllByTestId(/^item-/).map((el) => el.dataset.testid);
    expect(items).toEqual(["item-notices", "item-language", "item-bell", "item-setup"]);
  });

  it("has one menu button, in the shell's bar, not the page header", () => {
    render(<Shell><PageHeader title="Skills" /></Shell>);
    expect(within(header()).queryByRole("button", { name: "Open menu" })).toBeNull();
    const menu = screen.getByRole("button", { name: "Open menu" });
    expect(screen.getByTestId("app-header")).toContainElement(menu);
    expect(menu).toHaveClass("md:hidden");
    expect(menu).toHaveAttribute("data-ph-dead-click-ignore");
    fireEvent.click(menu);
    expect(toggleMobile).toHaveBeenCalledTimes(1);
  });

  it("renders the actions and what goes below in the page", () => {
    render(
      <Shell>
        <PageHeader
          title="Notifications"
          actions={<button type="button">Create</button>}
          below={<div role="tablist" aria-label="Sections" />}
        />
      </Shell>,
    );
    expect(within(screen.getByTestId("page-header-actions")).getByRole("button", { name: "Create" })).toBeInTheDocument();
    expect(within(header()).getByRole("tablist", { name: "Sections" })).toBeInTheDocument();
    expect(within(header()).queryByRole("heading")).toBeNull();
  });

  it("leaves the actions slot out when there are none", () => {
    render(<Shell><PageHeader title="Accounts" /></Shell>);
    expect(screen.queryByTestId("page-header-actions")).toBeNull();
  });
});
