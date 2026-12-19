import { describe, expect, it } from "vitest";
import { APP_NAV, BILLING_NAV, SETTINGS_NAV, isNavItemActive } from "./app-nav";

describe("the compact rail's navigation", () => {
  it("lists the main items in order — Home, Calendar, Media, Analytics, Channels — with no Studio tile or Integrations", () => {
    expect(APP_NAV.map((item) => item.href)).toEqual(["/app", "/calendar", "/media-library", "/analytics", "/settings/channels"]);
    expect(APP_NAV[0].label.id).toBe("nav.home");
    const destinations = APP_NAV.map((item) => item.href);
    expect(destinations).not.toContain("/accounts");
    expect(destinations).not.toContain("/ai-apps");
    expect(destinations).not.toContain("/settings/general");
    expect(destinations).not.toContain("/studio");
  });

  it.each([
    ["/settings/general", true],
    ["/settings/channels", false],
    ["/settings/ai-apps", true],
    ["/settings/api-keys", true],
    ["/accounts/abc", false],
    ["/accounts/abc/data", false],
    ["/settings/usage-history", true],
    ["/calendar", false],
  ])("Settings is active on %s: %s", (path, active) => {
    expect(isNavItemActive(SETTINGS_NAV, path)).toBe(active);
  });


  it.each([
    ["/settings/channels", true],
    ["/accounts/abc", true],
    ["/accounts/abc/data", true],
    ["/accounts/x/callback", true],
    ["/settings/general", false],
    ["/settings/channelsx", false],
    ["/accounts", false],
    ["/analytics", false],
  ])("Channels is active on %s: %s", (path, active) => {
    const channels = APP_NAV.find((item) => item.href === "/settings/channels")!;
    expect(isNavItemActive(channels, path)).toBe(active);
  });

  it("lights Home only on /app itself, and a tool on its subpaths", () => {
    const start = APP_NAV[0];
    const calendar = APP_NAV.find((item) => item.href === "/calendar")!;
    expect(isNavItemActive(start, "/app")).toBe(true);
    expect(isNavItemActive(start, "/app/x")).toBe(false);
    expect(isNavItemActive(start, "/studio/abc")).toBe(false);
    expect(isNavItemActive(calendar, "/calendar/day")).toBe(true);
    expect(isNavItemActive(calendar, "/calendars")).toBe(false);
    expect(isNavItemActive(calendar, null)).toBe(false);
  });
});
