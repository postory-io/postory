import { describe, expect, it } from "vitest";
import { legacySettingsHref, settingsSearchParams } from "./settingsRoutes";
import SettingsPage from "@/app/[lang]/settings/page";
import { redirect } from "next/navigation";

describe("lifecycle and legacy Settings links", () => {
  it.each([
    ["notifications", "/settings/general"],
    ["ai-instructions", "/settings/ai-instructions"],
    ["feeds", "/settings/feeds"],
    ["keys", "/settings/api-keys"],
    ["webhooks", "/settings/webhooks"],
  ])("opens the current destination of %s while keeping attribution", async (tab, path) => {
    await SettingsPage({ searchParams: Promise.resolve({ tab, from: "email", tag: ["a", "b"] }) });
    expect(redirect).toHaveBeenCalledWith(`${path}?tab=${tab}&from=email&tag=a&tag=b`);
  });

  it("keeps the old MCP alias and other query parameters", () => {
    expect(legacySettingsHref(settingsSearchParams({ tab: "mcp", from: "welcome" }))).toBe("/settings/ai-apps?from=welcome");
  });

  it("opens General for an unsectioned Settings bookmark", async () => {
    await SettingsPage({ searchParams: Promise.resolve({ from: "account-menu" }) });
    expect(redirect).toHaveBeenCalledWith("/settings/general?from=account-menu");
  });
});
