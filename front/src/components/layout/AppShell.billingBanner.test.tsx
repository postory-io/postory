/**
 * The one billing banner of the shell: at the top of the page and scrolled with
 * it, but above the page on the calendar, which opens scrolled to its hour
 * (review BILLING-08).
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { ProtectedLayoutClient } from "@/app/[lang]/(protected)/ProtectedLayoutClient";
import { AuthContext } from "@/contexts/AuthContext";
import { makeUser } from "@/test/factories/user";
import { renderWithProviders, screen } from "@/test/render";
import { makeAuthValue } from "@/test/render/providers";

const route = vi.hoisted(() => ({ pathname: "/calendar" }));
vi.mock("@/lib/i18n/usePathname", () => ({ usePathname: () => route.pathname }));
vi.mock("@/components/layout/AppSidebar", () => ({ AppSidebar: () => <nav /> }));
vi.mock("@/components/layout/topbar/TopBarFrame", () => ({ TopBarFrame: () => <div data-testid="app-header" /> }));
vi.mock("@/components/billing/BillingStatusBanners", () => ({
  BillingStatusBanners: () => <div data-testid="billing-banner" />,
}));

function renderAt(pathname: string) {
  route.pathname = pathname;
  renderWithProviders(
    <AuthContext.Provider value={makeAuthValue({ user: makeUser() })}>
      <ProtectedLayoutClient><p>page</p></ProtectedLayoutClient>
    </AuthContext.Provider>,
  );
  return { main: document.getElementById("main-content")!, banner: screen.getByTestId("billing-banner") };
}

afterEach(() => { route.pathname = "/calendar"; });

describe("the shell's billing banner", () => {
  it("stays above the calendar's scroller, under the bar, once", () => {
    const { main, banner } = renderAt("/calendar");
    expect(main).not.toContainElement(banner);
    expect(banner.compareDocumentPosition(main)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(screen.getByTestId("app-header").compareDocumentPosition(banner)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });

  it.each(["/media-library", "/analytics", "/app"])("scrolls with the page on %s, once", (pathname) => {
    const { main, banner } = renderAt(pathname);
    expect(main).toContainElement(banner);
  });
});
