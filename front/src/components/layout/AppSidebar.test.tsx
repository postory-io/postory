/**
 * The compact rail: the main items as
 * icon-over-label tiles, no section headings and no collapse toggle; Billing,
 * Settings and the account menu at its foot; no Integrations — MCP is a Settings tab, Channels a rail
 * item after Analytics, and the account menu no longer
 * repeats Settings.
 */
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { makeUser } from "@/test/factories";
import { renderWith } from "@/test/render/providers";
import { setPathname } from "@/test/setup";

import { AppSidebar } from "./AppSidebar";

vi.mock("./ProcessingTasksPoller", () => ({ ProcessingTasksPoller: () => null }));
vi.mock("@/components/feedback/FeedbackModal", () => ({ FeedbackModal: () => null }));

function renderRail(path: string) {
  setPathname(path);
  return renderWith(<AppSidebar isMobileOpen={false} onMobileClose={() => {}} />, {
    auth: { user: makeUser({ email: "rail@example.com", name: "Rail" }) },
  });
}

const rail = () => screen.getByTestId("app-sidebar");

describe("AppSidebar — the compact rail", () => {

  it("marks the open page's tile as current", () => {
    renderRail("/calendar");
    expect(within(rail()).getByRole("link", { name: "Calendar" })).toHaveAttribute("aria-current", "page");
    expect(within(rail()).getAllByRole("link").filter((link) => link.getAttribute("aria-current"))).toHaveLength(1);
  });

  it.each(["/settings/ai-apps", "/settings/general"])("lights Settings on %s", (path) => {
    renderRail(path);
    expect(within(rail()).getByRole("link", { name: "Settings" })).toHaveAttribute("aria-current", "page");
    expect(within(rail()).getAllByRole("link").filter((link) => link.getAttribute("aria-current"))).toHaveLength(1);
  });

  it.each(["/settings/channels", "/accounts/abc", "/accounts/abc/data"])("lights Channels, not Settings, on %s", (path) => {
    renderRail(path);
    expect(within(rail()).getByRole("link", { name: "Channels" })).toHaveAttribute("aria-current", "page");
    expect(within(rail()).getAllByRole("link").filter((link) => link.getAttribute("aria-current"))).toHaveLength(1);
  });


  it("opens the account menu from the avatar, without a second Settings entry", async () => {
    const user = userEvent.setup();
    renderRail("/calendar");
    await user.click(screen.getByTestId("account-menu-trigger"));
    expect(await screen.findByTestId("active-account-email")).toHaveTextContent("rail@example.com");
    const menu = screen.getByRole("menu");
    expect(within(menu).queryByRole("menuitem", { name: "Settings" })).not.toBeInTheDocument();
    // Feedback became the Help submenu.
    expect(within(menu).queryByRole("menuitem", { name: /Feedback/ })).not.toBeInTheDocument();
    expect(within(menu).getByRole("menuitem", { name: "Log out" })).toBeInTheDocument();
  });

});
