import { redirect } from "next/navigation";
import { describe, expect, it, vi } from "vitest";
import { screen } from "@/test/render";
import { makeUser } from "@/test/factories/user";
import { renderWith } from "@/test/render/providers";
import { setSearchParams } from "@/test/setup";
import GeneralSettingsPage from "./page";

vi.mock("@/components/settings/GeneralSettings", () => ({ GeneralSettings: () => <p>Account profile controls</p> }));
vi.mock("@/components/settings/NotificationsSettings", () => ({ NotificationsSettings: () => <p>Notification preferences</p> }));
vi.mock("@/components/settings/LocalAiSettings", () => ({ LocalAiSettings: () => <p>Local subscription switches</p> }));

const renderWithProviders = (ui: React.ReactElement) => renderWith(ui, { auth: { user: makeUser() } });

describe("Settings General", () => {
  it("puts local subscription switches first only on a capable local install", async () => {
    renderWith(<GeneralSettingsPage />, { auth: { user: makeUser({ local_ai_available: true }) } });
    const local = await screen.findByText("Local subscription switches");
    expect(local.compareDocumentPosition(screen.getByText("Notification preferences")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
  it("shows notifications and account controls in its General section", () => {
    renderWithProviders(<GeneralSettingsPage />);
    expect(screen.getByRole("heading", { name: "General" })).toBeInTheDocument();
    expect(screen.getByText("Notification preferences")).toBeInTheDocument();
    expect(screen.getByText("Account profile controls")).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "AI Instructions" })).not.toBeInTheDocument();
    expect(screen.queryByText("Local subscription switches")).not.toBeInTheDocument();
  });

  it.each(["ai-instructions", "feeds"])("keeps old %s links by redirecting to its Settings section", (tab) => {
    setSearchParams({ tab, from: "email" });
    renderWithProviders(<GeneralSettingsPage />);
    expect(redirect).toHaveBeenCalledWith(`/settings/${tab}?tab=${tab}&from=email`);
  });

  it("asks no notification preferences of an unverified email (they answer 401)", () => {
    renderWith(<GeneralSettingsPage />, { auth: { user: makeUser({ is_email_verified: false }) } });
    expect(screen.queryByText("Notification preferences")).not.toBeInTheDocument();
    expect(screen.getByText("Account profile controls")).toBeInTheDocument();
  });

  it("keeps old notification links on General", () => {
    setSearchParams({ tab: "notifications" });
    renderWithProviders(<GeneralSettingsPage />);
    expect(screen.getByText("Notification preferences")).toBeInTheDocument();
  });
});
