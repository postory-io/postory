/**
 * While the welcome gate sends an armed account to /welcome, the shell mounts no
 * page: a page's own effects ran before the gate's and Calendar's
 * `history.replaceState` undid the redirect on an in-app click.
 * A page the wizard is armed under stays mounted.
 */
import { useEffect } from "react";
import { describe, expect, it, vi } from "vitest";

import { AuthContext } from "@/contexts/AuthContext";
import { makeUser } from "@/test/factories/user";
import { renderWithProviders, screen } from "@/test/render";
import { makeAuthValue } from "@/test/render/providers";
import { mockRouter, setPathname } from "@/test/setup";
import type { UserResponse } from "@/types/auth";

import { AppShell } from "./AppShell";

vi.mock("@/components/layout/AppSidebar", () => ({
  AppSidebar: () => <nav data-testid="app-sidebar" />,
}));
vi.mock("@/components/layout/topbar/TopBarFrame", () => ({
  TopBarFrame: () => <div data-testid="app-header" />,
}));
vi.mock("@/components/billing/BillingStatusBanners", () => ({
  BillingStatusBanners: () => null,
}));

const awaiting = makeUser({
  is_email_verified: false,
  onboarding_checklist: { signup_welcome: "awaiting_verification" },
});
const armed = { ...awaiting, is_email_verified: true, onboarding_checklist: { signup_welcome: "pending" } };

const mounts = vi.fn();
function Page() {
  // Stands for Calendar's mount effects (its ?view= normalising).
  useEffect(() => {
    mounts();
  }, []);
  return <div data-testid="page" />;
}

function shell(user: UserResponse) {
  return (
    <AuthContext.Provider value={makeAuthValue({ user })}>
      <AppShell>
        <Page />
      </AppShell>
    </AuthContext.Provider>
  );
}

describe("AppShell under the signup welcome gate", () => {

  it("keeps the page a tab shows when the wizard is armed under it, mounted once", () => {
    mounts.mockClear();
    mockRouter.replace.mockClear();
    setPathname("/app");
    const { rerender } = renderWithProviders(shell(awaiting));
    rerender(shell(armed));
    expect(mockRouter.replace).not.toHaveBeenCalled();
    expect(screen.getByTestId("page")).toBeInTheDocument();
    expect(mounts).toHaveBeenCalledTimes(1);
  });
});
