import { StrictMode } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { IntlProvider } from "react-intl";
import { beforeEach, describe, expect, it, vi } from "vitest";

import enMessages from "@/locales/en.json";
import { ApiError } from "@/services/apiError";

const telegram = vi.hoisted(() => ({
  getTelegramStatus: vi.fn(),
  createTelegramLink: vi.fn(),
  disconnectTelegram: vi.fn(),
  sendTelegramTestMessage: vi.fn(),
}));

vi.mock("@/services/telegram", () => telegram);
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

import { TelegramChannelCard } from "./TelegramChannelCard";

beforeEach(() => {
  telegram.getTelegramStatus.mockResolvedValue({
    connected: true,
    tg_first_name: "Janet",
    connected_at: "2026-10-20T12:00:00Z",
    bot_username: "postory_bot",
  });
});

describe("TelegramChannelCard connected date", () => {
  it("formats the connected date in the app locale, not the browser's", async () => {
    // The words stay English: only the date's locale is under test.
    render(
      <IntlProvider
        locale="de"
        defaultLocale="en"
        messages={enMessages as Record<string, string>}
        onError={(err) => { throw err; }}
      >
        <TelegramChannelCard />
      </IntlProvider>,
    );

    const expected = new Intl.DateTimeFormat("de", {
      year: "numeric",
      month: "short",
      day: "numeric",
    }).format(new Date("2026-10-20T12:00:00Z"));
    const since = (enMessages as Record<string, string>)["settings.telegram.since"].replace("{date}", expected);
    expect(await screen.findByText(since)).toBeInTheDocument();
    expect(screen.queryByText(/Oct/)).not.toBeInTheDocument();
  });
});

describe("TelegramChannelCard connect failure", () => {
  const renderCard = () =>
    render(
      <IntlProvider
        locale="en"
        defaultLocale="en"
        messages={enMessages as Record<string, string>}
        onError={(err) => { throw err; }}
      >
        <TelegramChannelCard />
      </IntlProvider>,
    );

  beforeEach(() => {
    telegram.getTelegramStatus.mockResolvedValue({ connected: false, bot_username: "postory_bot" });
  });

  it.each([
    [503, "Telegram bot is unreachable (upstream).", "settings.telegram.error_unavailable"],
    [500, "Internal Server Error", "settings.telegram.connect_failed"],
  ])("a %s shows the catalogue message, never the server's English detail", async (status, detail, key) => {
    const { toast } = await import("sonner");
    telegram.createTelegramLink.mockRejectedValue(new ApiError(status, detail));
    renderCard();

    fireEvent.click(await screen.findByRole("button", { name: "Connect Telegram" }));

    const message = (enMessages as Record<string, string>)[key];
    expect(message).toBeTruthy();
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(message));
    expect(toast.error).not.toHaveBeenCalledWith(detail);
  });
});

describe("TelegramChannelCard status failure", () => {
  it("shows one toast however often the status load runs", async () => {
    const { toast } = await import("sonner");
    vi.mocked(toast.error).mockClear();
    telegram.getTelegramStatus.mockRejectedValue(new ApiError(500, "Internal Server Error"));
    render(
      <StrictMode>
        <IntlProvider locale="en" defaultLocale="en" messages={enMessages as Record<string, string>}>
          <TelegramChannelCard />
        </IntlProvider>
      </StrictMode>,
    );

    await waitFor(() => expect(toast.error).toHaveBeenCalled());
    const ids = new Set(vi.mocked(toast.error).mock.calls.map((call) => (call[1] as { id?: string } | undefined)?.id));
    expect(ids.size).toBe(1);
    expect([...ids][0]).toBeTruthy();
  });
});
