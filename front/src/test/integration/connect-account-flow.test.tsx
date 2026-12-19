/**
 * The OAuth consent + single-use-code exchange.
 *
 * An OAuth authorization code is single-use and the app mounts several
 * `PlatformConnectModal`s at once (the accounts page's own, plus the always-alive
 * one inside `XReauthProvider`). Everything here exists because a second exchange
 * of the same code is a hard failure the user sees as "connect is broken".
 *
 * The whole flow is driven the way the browser drives it: a stubbed
 * `window.open`, then a real `MessageEvent` on `window`. Nothing is mocked at a
 * module seam, so `platformConnectConfig`'s `parseCallback` + the real
 * `services/connectors` request bodies are all under test.
 */
import { http, HttpResponse } from "msw";
import { toast } from "sonner";
import { describe, expect, it, vi } from "vitest";

import { ConnectAccountsModal } from "@/components/connectors/ConnectAccountsModal";
import { ConnectorCard } from "@/components/connectors/ConnectorCard";
import { PlatformConnectModal } from "@/components/connectors/PlatformConnectModal";
import { XReauthProvider } from "@/components/connectors/XReauthProvider";

import { suspendedConnector } from "@/test/factories/connectors";
import { postCallbackMessage, stubClipboard, stubLocation, stubWindowOpen } from "@/test/fakes/browser";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { renderWithAuth } from "@/test/render/auth";
import { act, fireEvent, renderWithProviders, screen, userEvent, waitFor, within } from "@/test/render";
import { mockRouter } from "@/test/setup";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

vi.setConfig({ testTimeout: 30_000 });

const THREADS_CALLBACK = "/api/accounts/threads/callback";
const X_CALLBACK = "/api/accounts/x/callback";

/** Wait for the popup handshake — proof the auth URL round trip finished. */
async function awaitPopupOpened(popup: { document: { write: unknown } }) {
  await waitFor(() => expect(popup.document.write).toHaveBeenCalled());
}

/**
 * Focus this tab again as if `elapsedMs` had passed.
 *
 * The stall watchdog reads the wall clock on every wake (a backgrounded mobile
 * tab runs no timers), so moving `Date.now()` is enough — no fake timers, which
 * would fight userEvent and msw for the rest of the file.
 */
function returnToTabAfter(elapsedMs: number) {
  const at = Date.now() + elapsedMs;
  const nowSpy = vi.spyOn(Date, "now").mockReturnValue(at);
  try {
    act(() => window.dispatchEvent(new Event("focus")));
  } finally {
    nowSpy.mockRestore();
  }
}

describe("ConnectAccountsModal presentation", () => {
  it("is Settings → Channels' own Add channel picker (one modal everywhere)", () => {
    renderWithProviders(
      <ConnectAccountsModal open onOpenChange={vi.fn()} />,
    );

    expect(screen.getByRole("dialog", { name: "Add channel" })).toBeInTheDocument();
    expect(screen.getByText("Pick a network to connect.")).toBeInTheDocument();
    const tiles = within(screen.getByTestId("add-account-menu")).getAllByRole("button");
    expect(tiles.slice(0, 4).map((t) => t.dataset.testid)).toEqual([
      "add-account-x", "add-account-threads", "add-account-bluesky", "add-account-linkedin",
    ]);
    // Personal profiles only: named LinkedIn, its note says so.
    expect(screen.getByTestId("add-account-linkedin")).toHaveTextContent("LinkedInPersonal profile");
    // The old picker's pitch is gone.
    expect(screen.queryByText("Get the most out of Postory by linking your channels.")).toBeNull();
  });

  it("takes the heading of where it opens from", () => {
    renderWithProviders(
      <ConnectAccountsModal open onOpenChange={vi.fn()} title="Connect a channel to publish from the chat" />,
    );
    expect(screen.getByRole("dialog", { name: "Connect a channel to publish from the chat" })).toBeInTheDocument();
  });

  it("a pick opens that network's drawer; closing the drawer ends the flow", async () => {
    const onOpenChange = vi.fn();
    const user = userEvent.setup();
    renderWithProviders(<ConnectAccountsModal open onOpenChange={onOpenChange} />);
    await user.click(screen.getByTestId("add-account-threads"));
    expect(await screen.findByText("Connect Threads")).toBeInTheDocument();
    expect(screen.queryByTestId("add-account-x")).toBeNull();
    expect(onOpenChange).not.toHaveBeenCalled();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
  });
});

describe("Connecting Threads from the onboarding picker", () => {
  it("exchanges the code once, carries the entry point, and remembers the picker was satisfied", async () => {
    const { popup } = stubWindowOpen();
    server.use(
      http.post(api(THREADS_CALLBACK), () => HttpResponse.json({ id: "conn-1" })),
    );
    const requests = captureRequests();
    const onConnected = vi.fn();
    const user = userEvent.setup();
    renderWithProviders(
      <ConnectAccountsModal
        open
        onOpenChange={vi.fn()}
        onConnected={onConnected}
        entryPoint="onboarding"
      />,
    );

    const threadsButton = screen.getByRole("button", { name: /Threads/ });
    await user.click(threadsButton);
    // The consent drawer, not a redirect — the user sees the scopes first.
    await screen.findByText("Connect Threads");
    await user.click(screen.getByRole("button", { name: "Connect with Threads" }));
    await awaitPopupOpened(popup);

    await act(async () => {
      postCallbackMessage("threads_oauth_callback", { code: "auth-code-1", state: "st-1" });
    });

    await waitFor(() => expect(onConnected).toHaveBeenCalledTimes(1));
    const [authUrl] = await requests.matching("/api/accounts/threads/auth-url");
    expect(authUrl.method).toBe("GET");
    const [exchange] = await requests.matching(THREADS_CALLBACK);
    expect(exchange.method).toBe("POST");
    expect(exchange.jsonBody).toEqual({ code: "auth-code-1", state: "st-1", entry_point: "onboarding" });
    expect(mockRouter.push).toHaveBeenCalledWith("/settings/channels");
  });
});

describe("The user declines on the provider's page", () => {
  it("spends no code, says so plainly, and leaves a retry fully working", async () => {
    const { popup } = stubWindowOpen();
    server.use(http.post(api(THREADS_CALLBACK), () => HttpResponse.json({ id: "conn-1" })));
    const requests = captureRequests();
    const onConnected = vi.fn();
    const user = userEvent.setup();
    renderWithProviders(
      <PlatformConnectModal
        platform="threads"
        open
        onOpenChange={vi.fn()}
        onConnected={onConnected}
      />,
    );

    await user.click(screen.getByRole("button", { name: "Connect with Threads" }));
    await awaitPopupOpened(popup);

    await act(async () => {
      postCallbackMessage("threads_oauth_callback", { error: "access_denied" });
    });

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Authorization was denied"));
    expect(await requests.count(THREADS_CALLBACK)).toBe(0);
    expect(onConnected).not.toHaveBeenCalled();

    // The cross-instance `inFlight` guard must have been released in `finally`,
    // or the retry silently does nothing forever.
    await act(async () => {
      postCallbackMessage("threads_oauth_callback", { code: "auth-code-2", state: "st-2" });
    });

    await waitFor(() => expect(onConnected).toHaveBeenCalledTimes(1));
    const [exchange] = await requests.matching(THREADS_CALLBACK);
    expect(exchange.jsonBody).toEqual({ code: "auth-code-2", state: "st-2", entry_point: undefined });
  });
});

describe("The same callback arrives twice in one tick", () => {
  it("exchanges the single-use code exactly once", async () => {
    const { popup } = stubWindowOpen();
    server.use(http.post(api(THREADS_CALLBACK), () => HttpResponse.json({ id: "conn-1" })));
    const requests = captureRequests();
    const onConnected = vi.fn();
    const user = userEvent.setup();
    renderWithProviders(
      <PlatformConnectModal
        platform="threads"
        open
        onOpenChange={vi.fn()}
        onConnected={onConnected}
      />,
    );

    await user.click(screen.getByRole("button", { name: "Connect with Threads" }));
    await awaitPopupOpened(popup);

    await act(async () => {
      postCallbackMessage("threads_oauth_callback", { code: "auth-code-3", state: "st-3" });
      postCallbackMessage("threads_oauth_callback", { code: "auth-code-3", state: "st-3" });
    });

    await waitFor(() => expect(onConnected).toHaveBeenCalled());
    // A replay of a spent code fails at the provider and reads as "connect broken".
    expect(await requests.count(THREADS_CALLBACK)).toBe(1);
    expect(onConnected).toHaveBeenCalledTimes(1);
  });
});

describe("The always-mounted X reauth modal must not hijack a page's own connect", () => {
  it("lets the open page-level modal own the callback, with its own entry point and no reauth toast", async () => {
    const { popup } = stubWindowOpen();
    server.use(http.post(api(X_CALLBACK), () => HttpResponse.json({ id: "conn-x" })));
    const requests = captureRequests();
    const onConnected = vi.fn();
    const user = userEvent.setup();
    renderWithProviders(
      <XReauthProvider>
        <PlatformConnectModal
          platform="x"
          open
          onOpenChange={vi.fn()}
          onConnected={onConnected}
          entryPoint="accounts_page"
        />
      </XReauthProvider>,
    );

    await user.click(screen.getByRole("button", { name: "Connect with X" }));
    await awaitPopupOpened(popup);

    await act(async () => {
      postCallbackMessage("x_oauth_callback", { code: "x-code", state: "x-state" });
    });

    await waitFor(() => expect(onConnected).toHaveBeenCalledTimes(1));
    expect(await requests.count(X_CALLBACK)).toBe(1);
    const [exchange] = await requests.matching(X_CALLBACK);
    // `x_reauth` here would misattribute a normal connect as a forced migration.
    expect(exchange.jsonBody).toEqual({
      code: "x-code",
      state: "x-state",
      entry_point: "accounts_page",
    });
    expect(toast.success).not.toHaveBeenCalledWith(
      "X reconnected — you can retry your action now.",
    );
  });
});

describe("A callback from a foreign origin", () => {
  it("is inert: no exchange, no state change, no toast", async () => {
    const { popup } = stubWindowOpen();
    server.use(http.post(api(THREADS_CALLBACK), () => HttpResponse.json({ id: "conn-1" })));
    const requests = captureRequests();
    const onConnected = vi.fn();
    const user = userEvent.setup();
    renderWithProviders(
      <PlatformConnectModal
        platform="threads"
        open
        onOpenChange={vi.fn()}
        onConnected={onConnected}
      />,
    );

    await user.click(screen.getByRole("button", { name: "Connect with Threads" }));
    await awaitPopupOpened(popup);

    await act(async () => {
      postCallbackMessage(
        "threads_oauth_callback",
        { code: "stolen-code", state: "stolen-state" },
        "https://evil.example",
      );
    });

    expect(await requests.count(THREADS_CALLBACK)).toBe(0);
    expect(onConnected).not.toHaveBeenCalled();
    expect(toast.error).not.toHaveBeenCalled();
  });
});

describe("A slot-suspended connector preserves history but is not usable", () => {
  it("offers slot-purchase/disconnect without a retired per-scan purchase", async () => {
    const connection = suspendedConnector({ platform: "x", platform_username: "tester" });
    const onDisconnect = vi.fn();
    const user = userEvent.setup();
    renderWithAuth(
      <ConnectorCard
        platform={{ id: "x", name: "X", iconSlug: "x" }}
        connection={connection}
        onDisconnect={onDisconnect}
        isDisconnecting={false}
      />,
    );

    expect(screen.getByText(/can't be used or seen anywhere else/)).toBeInTheDocument();
    expect(screen.queryByText(/\$5|top up|balance/i)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Get more channels/ }));
    expect(mockRouter.push).toHaveBeenCalledWith("/settings/channels?buy-slot=1");

    // Disconnect is destructive and irreversible: it must ask first. It lives in
    // the ⋮ menu in every state — the card has no inline Disconnect button.
    expect(screen.queryByRole("button", { name: /Disconnect/ })).not.toBeInTheDocument();
    fireEvent.pointerDown(screen.getByTestId("connector-menu"), { button: 0, ctrlKey: false });
    await user.click(await screen.findByRole("menuitem", { name: /Disconnect/ }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("Disconnect @tester?")).toBeInTheDocument();
    expect(onDisconnect).not.toHaveBeenCalled();
    await user.click(within(dialog).getByRole("button", { name: "Disconnect" }));
    expect(onDisconnect).toHaveBeenCalledTimes(1);
  });
});

/**
 * The authorization that never comes back.
 *
 * A user started the X flow several times and never returned: X had swallowed
 * the `authorize` params behind its own sign-in wall, so no callback ever
 * reached us. Every request we served was a 200, the modal spun, and they
 * cancelled out each time with nothing to act on.
 * The flow must end in guidance, and it must leave a trace we can count.
 */
describe("An authorization that never comes back", () => {
  it("stops before OAuth in a detected embedded browser and copies a secure handoff", async () => {
    vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(
      "Mozilla/5.0 (iPhone) AppleWebKit/605.1.15 Mobile/15E148 Instagram 400.0",
    );
    const user = userEvent.setup();
    const { writeText } = stubClipboard();
    const requests = captureRequests();
    server.use(
      http.post(api("/api/auth/browser-handoff"), () =>
        HttpResponse.json({
          handoff_token: "handoff-ticket",
          expires_in: 600,
          destination: "/accounts?connect=x",
        }),
      ),
    );
    renderWithProviders(
      <PlatformConnectModal platform="x" open onOpenChange={vi.fn()} entryPoint="accounts_page" />,
    );

    await user.click(screen.getByRole("button", { name: "Connect with X" }));
    const panel = await screen.findByTestId("browser-handoff-panel");
    expect(within(panel).getByText(/inside Instagram/)).toBeInTheDocument();
    expect(await requests.count("/api/accounts/x/auth-url")).toBe(0);

    await user.click(within(panel).getByTestId("browser-handoff-copy"));
    await waitFor(() =>
      expect(writeText).toHaveBeenCalledWith(
        "http://localhost:3000/browser-handoff#token=handoff-ticket",
      ),
    );
    const [handoff] = await requests.matching("/api/auth/browser-handoff");
    expect(handoff.jsonBody).toEqual({ surface: "accounts", platform: "x" });
  });

  it("redirects the popup from inside the popup, not from the throttled opener", async () => {
    const { popup, calls } = stubWindowOpen();
    const user = userEvent.setup();
    renderWithProviders(
      <PlatformConnectModal platform="x" open onOpenChange={vi.fn()} />,
    );

    await user.click(screen.getByRole("button", { name: "Connect with X" }));
    await awaitPopupOpened(popup);

    // about:blank first — a direct window.open(auth_url) is intercepted by the
    // native app on mobile.
    expect(calls[0][0]).toBe("about:blank");
    const written = popup.document.write.mock.calls[0][0] as string;
    expect(written).toContain('http-equiv="refresh"');
    expect(written).toContain("https://x.com/i/oauth2/authorize");
  });

  it("offers a way out when the user comes back to this tab with nothing", async () => {
    const { popup } = stubWindowOpen();
    const onConnected = vi.fn();
    const user = userEvent.setup();
    renderWithProviders(
      <PlatformConnectModal
        platform="x"
        open
        onOpenChange={vi.fn()}
        onConnected={onConnected}
      />,
    );

    await user.click(screen.getByRole("button", { name: "Connect with X" }));
    await awaitPopupOpened(popup);
    // Returning within seconds is a tab switch, not a dead end.
    act(() => window.dispatchEvent(new Event("focus")));
    expect(screen.queryByTestId("platform-connect-stalled")).not.toBeInTheDocument();

    returnToTabAfter(25_000);

    const panel = await screen.findByTestId("platform-connect-stalled", undefined, {
      timeout: 5_000,
    });
    // A regular browser: X refused the sign-in on its own page. Not the
    // in-app-browser handoff — the user is already in Safari or Chrome.
    expect(within(panel).getByTestId("connect-stalled-help")).toBeInTheDocument();
    expect(within(panel).getByText("X didn’t finish connecting")).toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: "Try again" })).toBeEnabled();
    expect(within(panel).queryByText(/Open Postory in Safari or Chrome/)).toBeNull();
    expect(within(panel).queryByRole("button", { name: "Copy secure link" })).toBeNull();
    expect(onConnected).not.toHaveBeenCalled();
  });

  it("can recover with a one-time link for the system browser after a stall in an in-app browser", async () => {
    vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(
      "Mozilla/5.0 (iPhone) AppleWebKit/605.1.15 Mobile/15E148 Instagram 400.0",
    );
    const { popup } = stubWindowOpen();
    stubLocation("http://localhost:3000/accounts");
    const user = userEvent.setup();
    const { writeText } = stubClipboard();
    server.use(
      http.post(api("/api/auth/browser-handoff"), () =>
        HttpResponse.json({
          handoff_token: "recovery-ticket",
          expires_in: 600,
          destination: "/accounts?connect=x",
        }),
      ),
    );
    renderWithProviders(
      <PlatformConnectModal platform="x" open onOpenChange={vi.fn()} />,
    );

    await user.click(screen.getByRole("button", { name: "Connect with X" }));
    // Detected before OAuth; the user insists on this browser, and it stalls.
    await user.click(await screen.findByRole("button", { name: "Try in this browser" }));
    await awaitPopupOpened(popup);
    returnToTabAfter(25_000);
    const panel = await screen.findByTestId("platform-connect-stalled", undefined, {
      timeout: 5_000,
    });
    expect(within(panel).getByText(/Open Postory in Safari or Chrome/)).toBeInTheDocument();
    expect(within(panel).queryByTestId("connect-stalled-help")).toBeNull();

    await user.click(screen.getByTestId("browser-handoff-copy"));

    await waitFor(() =>
      expect(writeText).toHaveBeenCalledWith(
        "http://localhost:3000/browser-handoff#token=recovery-ticket",
      ),
    );
  });

  it("still completes normally — a popup closing after success is not a stall", async () => {
    const { popup } = stubWindowOpen();
    server.use(http.post(api(X_CALLBACK), () => HttpResponse.json({ id: "conn-x" })));
    const onConnected = vi.fn();
    const user = userEvent.setup();
    renderWithProviders(
      <PlatformConnectModal
        platform="x"
        open
        onOpenChange={vi.fn()}
        onConnected={onConnected}
      />,
    );

    await user.click(screen.getByRole("button", { name: "Connect with X" }));
    await awaitPopupOpened(popup);
    await act(async () => {
      postCallbackMessage("x_oauth_callback", { code: "c", state: "s" });
      popup.close();
    });

    await waitFor(() => expect(onConnected).toHaveBeenCalledTimes(1));
    expect(screen.queryByTestId("platform-connect-stalled")).not.toBeInTheDocument();
  });
});
