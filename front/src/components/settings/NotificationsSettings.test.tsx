import { renderWithProviders as render, screen, waitFor } from "@/test/render";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { NotificationPreferences } from "@/types/notification-preferences";

const notificationPreferences = vi.hoisted(() => ({
  getNotificationPreferences: vi.fn(),
  updateNotificationPreferences: vi.fn(),
}));

vi.mock("@/services/notification-preferences", () => notificationPreferences);
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
vi.mock("@/components/settings/TelegramChannelCard", () => ({
  TelegramChannelCard: () => <div data-testid="telegram-card" />,
}));

import { NotificationsSettings } from "./NotificationsSettings";

const storedPreferences: NotificationPreferences = {
  onboarding_enabled: true,
  digest_enabled: true,
  alerts_enabled: true,
  product_alerts_enabled: true,
  retention_enabled: true,
  news_enabled: false,
  telegram_enabled: false,
};

beforeEach(() => {
  notificationPreferences.getNotificationPreferences.mockResolvedValue(storedPreferences);
  notificationPreferences.updateNotificationPreferences.mockImplementation(
    async (patch: Partial<NotificationPreferences>) => ({ ...storedPreferences, ...patch }),
  );
});

describe("NotificationsSettings email preferences", () => {

  it("hides the email card on a server that sends no letters", async () => {
    notificationPreferences.getNotificationPreferences.mockResolvedValue({ ...storedPreferences, mail_available: false });
    render(<NotificationsSettings />);

    expect(await screen.findByTestId("telegram-card")).toBeInTheDocument();
    expect(screen.queryByText("Email Notifications")).not.toBeInTheDocument();
    expect(screen.queryByRole("switch", { name: "Setup guidance" })).not.toBeInTheDocument();
  });

  it("a failed load says so and Retry brings the settings", async () => {
    notificationPreferences.getNotificationPreferences.mockRejectedValueOnce(new Error("offline"));
    render(<NotificationsSettings />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't load your notification settings. Try again.");
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByRole("switch", { name: "Account & problem alerts" })).toBeChecked();
    expect(screen.getByTestId("telegram-card")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("updates the product-alert preference from the account-alert switch", async () => {
    render(<NotificationsSettings />);

    await userEvent.click(
      await screen.findByRole("switch", { name: "Account & problem alerts" }),
    );

    await waitFor(() =>
      expect(notificationPreferences.updateNotificationPreferences).toHaveBeenCalledWith({
        product_alerts_enabled: false,
      }),
    );
  });
});
