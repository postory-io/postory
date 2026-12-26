/**
 * The Telegram connect drawer: `PlatformConnectModal` hands
 * the Telegram tile to it; it issues a connect token for the chosen kind, shows
 * the bot's deep links, and polls until the bot's webhook finished the connect.
 */
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { PlatformConnectModal } from "@/components/connectors/PlatformConnectModal";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { renderWithProviders, screen, userEvent, waitFor } from "@/test/render";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
vi.setConfig({ testTimeout: 30_000 });

const BOT = "postory_test_bot";

function connectStarts(kinds: string[]) {
  server.use(
    http.post(api("/api/accounts/telegram/connect"), async ({ request }) => {
      const { kind } = (await request.json()) as { kind: string };
      kinds.push(kind);
      const token = `tok-${kind}`;
      return HttpResponse.json({
        token,
        kind,
        bot_username: BOT,
        start_link: `https://t.me/${BOT}?start=${token}`,
        add_link: kind === "channel"
          ? `https://t.me/${BOT}?startchannel&admin=post_messages`
          : `https://t.me/${BOT}?startgroup=${token}&admin=delete_messages`,
        expires_at: "2026-11-24T18:00:00Z",
      });
    }),
  );
}

/** The 2.5 s between two polls, cut short; every other interval runs as it is. */
function pollSoon() {
  const real = globalThis.setInterval;
  vi.spyOn(globalThis, "setInterval").mockImplementation(((run: () => void, ms?: number) =>
    real(run, ms === 2500 ? 50 : ms)) as typeof setInterval);
}

describe("Telegram connect drawer", () => {
  it("shows a channel's two links, then a group's one, each with a fresh token", async () => {
    const kinds: string[] = [];
    connectStarts(kinds);
    server.use(http.get(api("/api/accounts/telegram/connect/:token"), () =>
      HttpResponse.json({ state: "waiting", code: null, connection: null })));
    renderWithProviders(<PlatformConnectModal platform="telegram" open onOpenChange={() => {}} />);

    expect(await screen.findByRole("link", { name: /open the bot/i })).toHaveAttribute(
      "href", `https://t.me/${BOT}?start=tok-channel`);
    expect(screen.getByRole("link", { name: /add to a channel/i })).toHaveAttribute(
      "href", `https://t.me/${BOT}?startchannel&admin=post_messages`);

    await userEvent.click(screen.getByRole("radio", { name: /group/i }));
    expect(await screen.findByRole("link", { name: /add to a group/i })).toHaveAttribute(
      "href", `https://t.me/${BOT}?startgroup=tok-group&admin=delete_messages`);
    // A group starts in the bot too: the code that confirms it goes there.
    expect(screen.getByRole("link", { name: /open the bot/i })).toHaveAttribute(
      "href", `https://t.me/${BOT}?start=tok-group`);
    expect(screen.getByTestId("telegram-group-command")).toHaveClass("ph-no-capture");
    expect(kinds).toEqual(["channel", "group"]);
  });

  it("hands the connection over once the bot's webhook connected the chat", async () => {
    pollSoon();
    connectStarts([]);
    server.use(http.get(api("/api/accounts/telegram/connect/:token"), () =>
      HttpResponse.json({
        state: "connected",
        code: null,
        connection: { id: "c1", platform: "telegram", platform_username: "news", platform_display_name: "News" },
      })));
    const onConnected = vi.fn();
    const onOpenChange = vi.fn();
    renderWithProviders(
      <PlatformConnectModal platform="telegram" open onOpenChange={onOpenChange} onConnected={onConnected} />,
    );

    await waitFor(() => expect(onConnected).toHaveBeenCalledTimes(1));
    expect(onConnected.mock.calls[0][0]).toMatchObject({ id: "c1", platform: "telegram" });
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it("names the held chat and who added it, and connects only with the code from Telegram", async () => {
    pollSoon();
    connectStarts([]);
    server.use(http.get(api("/api/accounts/telegram/connect/:token"), () =>
      HttpResponse.json({
        state: "confirm",
        code: null,
        connection: null,
        chat: { title: "Team news", type: "channel", username: null },
        added_by: { name: "Vic", username: "vic" },
      })));
    const codes: string[] = [];
    server.use(http.post(api("/api/accounts/telegram/connect/:token/confirm"), async ({ request }) => {
      const { code } = (await request.json()) as { code: string };
      codes.push(code);
      if (code !== "123456") {
        return HttpResponse.json(
          { detail: "That code is not right.", code: "telegram_code_wrong", tries_left: 4 }, { status: 422 });
      }
      return HttpResponse.json({
        state: "connected",
        code: null,
        connection: { id: "c1", platform: "telegram", platform_username: null, platform_display_name: "Team news" },
      });
    }));
    const onConnected = vi.fn();
    renderWithProviders(<PlatformConnectModal platform="telegram" open onOpenChange={() => {}} onConnected={onConnected} />);

    expect(await screen.findByText(/connect team news\?/i)).toBeInTheDocument();
    expect(screen.getByText(/added in telegram by vic @vic/i)).toBeInTheDocument();
    const input = screen.getByRole("textbox", { name: /code from telegram/i });
    await userEvent.type(input, "654321");
    await userEvent.click(screen.getByRole("button", { name: /^connect$/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/that code is not right/i);
    expect(onConnected).not.toHaveBeenCalled();

    await userEvent.clear(input);
    await userEvent.type(input, "123456");
    await userEvent.click(screen.getByRole("button", { name: /^connect$/i }));
    await waitFor(() => expect(onConnected).toHaveBeenCalledTimes(1));
    expect(codes).toEqual(["654321", "123456"]);
  });

  it("says why the connect failed, by its code, and offers a retry", async () => {
    pollSoon();
    connectStarts([]);
    server.use(http.get(api("/api/accounts/telegram/connect/:token"), () =>
      HttpResponse.json({ state: "failed", code: "bot_cannot_post", connection: null })));
    renderWithProviders(<PlatformConnectModal platform="telegram" open onOpenChange={() => {}} />);

    expect(await screen.findByText(/the bot can't post there/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /try again/i })).toBeInTheDocument();
  });
});
