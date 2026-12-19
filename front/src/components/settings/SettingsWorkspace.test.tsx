import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, renderWithProviders, screen, within } from "@/test/render";
import { setPathname } from "@/test/setup";
import { SettingsWorkspace } from "./SettingsWorkspace";
import { SETTINGS_TABS } from "./settingsTabs";
import AiInstructionsPage from "@/app/[lang]/settings/ai-instructions/page";
import FeedsPage from "@/app/[lang]/settings/feeds/page";
import ApiKeysPage from "@/app/[lang]/settings/api-keys/page";
import WebhooksPage from "@/app/[lang]/settings/webhooks/page";
import { MobileSidebarProvider } from "@/contexts/MobileSidebarContext";
import { TopBarProvider } from "@/components/layout/topbar/TopBarContext";
import { TopBarFrame } from "@/components/layout/topbar/TopBarFrame";
import { SecondaryRailProvider, useSecondaryRailSlot } from "@/components/layout/SecondaryRail";

// The page's title goes to the shell's bar (its one h1); the bar's own items fetch.
// The top bar's language menu asks who is signed in.
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: null, isLoading: false, refreshUser: async () => {} }) }));
vi.mock("@/components/layout/topbar/TopBarNotices", () => ({ TopBarNotices: () => null }));
vi.mock("@/components/onboarding/OnboardingPopover", () => ({ OnboardingPopover: () => null }));
vi.mock("@/components/layout/NotificationBell", () => ({ NotificationBell: () => null }));

vi.mock("@/components/settings/AIInstructionsSettings", () => ({ AIInstructionsSettings: () => <div data-testid="instructions-panel" /> }));
vi.mock("@/components/feeds/FeedsPanel", () => ({ FeedsPanel: () => <div data-testid="feeds-panel" /> }));
vi.mock("@/components/mcp/ApiKeysPanel", () => ({ ApiKeysPanel: () => <div data-testid="keys-panel" /> }));
vi.mock("@/components/mcp/WebhooksPanel", () => ({ WebhooksPanel: () => <div data-testid="webhooks-panel" /> }));

/** The shell's slot beside the page, as AppShell wires it: the sections panel portals there. */
function Shell({ children }: { children: React.ReactNode }) {
  const { setTarget, api } = useSecondaryRailSlot();
  return (
    <SecondaryRailProvider value={api}>
      <div ref={setTarget} />
      <div>{children}</div>
    </SecondaryRailProvider>
  );
}

const realMatchMedia = window.matchMedia;
/** lg+ (`wide`) or below it: the panel pins only from lg. */
function setWide(wide: boolean) {
  window.matchMedia = ((query: string) => ({
    matches: wide, media: query, onchange: null,
    addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {}, dispatchEvent: () => false,
  })) as never;
}

beforeEach(() => setWide(true));
afterEach(() => {
  window.matchMedia = realMatchMedia;
  localStorage.clear();
});

describe("Settings sections", () => {


  it.each([
    ["/settings/channels", "full"],
    ["/settings/ai-apps", "full"],
    ["/settings/general", "contained"],
    ["/settings/api-keys", "contained"],
    ["/settings/billing", "contained"],
  ] as const)("lays %s out %s, as its tab declares", (path, layout) => {
    setPathname(path);
    const { container } = renderWithProviders(<SettingsWorkspace><div /></SettingsWorkspace>);
    const body = container.querySelector("[data-settings-layout]");
    expect(body).toHaveAttribute("data-settings-layout", layout);
    if (layout === "full") expect(body?.className).not.toMatch(/max-w-/);
    else expect(body?.className).toMatch(/max-w-4xl/);
  });


  it("collapses on the toggle, remembered under its own key; collapsed, the page starts clear of the toggle", () => {
    setPathname("/settings/general");
    renderWithProviders(<Shell><SettingsWorkspace><div /></SettingsWorkspace></Shell>);
    fireEvent.click(screen.getByTestId("settings-panel-toggle"));
    expect(screen.getByTestId("settings-panel")).toHaveAttribute("data-state", "collapsed");
    expect(localStorage.getItem("postory-settings-panel-pinned")).toBe("0");
    expect(screen.queryByRole("navigation", { name: "Settings sections" })).not.toBeInTheDocument();
    const body = document.querySelector("[data-settings-layout]");
    expect(body?.className).toMatch(/md:pl-\[var\(--side-panel-inset,1rem\)\]/);
    expect(body?.parentElement?.className).toMatch(/md:\[--side-panel-inset:56px\]/);
    // The section heading's line is the panel head's (the toggle's centre, 27px down), pinned or not.
    expect(screen.getByTestId("page-header")).toHaveClass("md:pt-[13px]");
  });

  it("declares a layout on every tab: full for Channels, MCP, Skills, Elements and Connectors only", () => {
    const full = SETTINGS_TABS.flat().filter((tab) => tab.layout === "full").map((tab) => tab.href);
    expect(full).toEqual(["/settings/channels", "/settings/ai-apps", "/settings/skills", "/settings/elements", "/settings/sets", "/settings/connectors"]);
  });
});
