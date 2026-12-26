/**
 * The connect handshake after Cross-Origin-Opener-Policy.
 *
 * X, Threads and Bluesky all serve their authorize page with
 * `Cross-Origin-Opener-Policy: same-origin`, which puts our popup in a new
 * browsing-context group. Two things then break at once, and both of them lie
 * to the user about a flow that is working:
 *   - the opener's WindowProxy detaches, so `popup.closed` reads `true` about a
 *     second after the redirect and the old poller showed a "it stalled" panel;
 *   - inside the popup `window.opener` is `null`, so the callback page skipped
 *     its postMessage branch and spent the single-use code in the popup, where
 *     nobody was looking.
 * So `oauth_connect_stalled{popup_closed}` fired about a second in,
 * `oauth_connect_completed` never fired, and people shown "stalled" often
 * connected anyway, seconds later.
 *
 * Both halves of the replacement — modal and callback page — are exercised
 * here, against a real `BroadcastChannel`.
 */
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import XCallback from "@/app/[lang]/accounts/x/callback/page";
import { PlatformConnectModal } from "@/components/connectors/PlatformConnectModal";
import {
  CLAIM_WAIT_MS,
  OAUTH_CONNECT_CHANNEL,
  clearOAuthPopupMarker,
  markOAuthPopupOpen,
  readOAuthPopupNonce,
} from "@/lib/oauthConnectChannel";
import { CONNECTORS_CHANGED_EVENT } from "@/services/connectors";
import { postCallbackMessage, stubWindowOpen } from "@/test/fakes/browser";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { act, renderWithProviders, screen, userEvent, waitFor } from "@/test/render";
import { setSearchParams } from "@/test/setup";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

vi.setConfig({ testTimeout: 30_000 });

const X_CALLBACK = "/api/accounts/x/callback";
const MSG_TYPE = "x_oauth_callback";

/** jsdom's real window.close() tears the document down mid-test. */
const originalClose = window.close;
beforeEach(() => {
  window.close = vi.fn();
  server.use(http.post(api(X_CALLBACK), () => HttpResponse.json({ id: "conn-x" })));
});
afterEach(() => {
  vi.useRealTimers();
  window.close = originalClose;
  clearOAuthPopupMarker(MSG_TYPE);
});

/** Wait for the popup handshake — proof the auth URL round trip finished. */
async function awaitPopupOpened(popup: { document: { write: unknown } }) {
  await waitFor(() => expect(popup.document.write).toHaveBeenCalled());
}

async function startXConnect(props: Record<string, unknown> = {}) {
  const { popup } = stubWindowOpen();
  const user = userEvent.setup();
  renderWithProviders(
    <PlatformConnectModal platform="x" open onOpenChange={vi.fn()} {...props} />,
  );
  await user.click(screen.getByRole("button", { name: "Connect with X" }));
  await awaitPopupOpened(popup);
  return { popup };
}

describe("the modal side", () => {
  it("does not call a detached popup a stall — COOP flips `closed` on a live flow", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { popup } = await startXConnect();

    act(() => popup.close());
    // Comfortably longer than the 500 ms poller this replaced.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1_200);
    });

    expect(screen.queryByTestId("platform-connect-stalled")).not.toBeInTheDocument();
  });

  it("calls it a stall only past the deadline, and in a regular browser says X refused, not 'open Chrome'", async () => {
    const { popup } = await startXConnect();
    act(() => popup.close());

    // The user comes back a minute later with nothing: X never redirected.
    vi.spyOn(Date, "now").mockReturnValue(Date.now() + 60_000);
    act(() => window.dispatchEvent(new Event("focus")));

    const stalled = await screen.findByTestId("platform-connect-stalled");
    expect(stalled).toHaveTextContent("X didn’t finish connecting");
    expect(screen.queryByTestId("browser-handoff-panel")).not.toBeInTheDocument();
  });

  it("completes over the broadcast channel, which COOP cannot detach", async () => {
    const requests = captureRequests();
    const onConnected = vi.fn();
    await startXConnect({ onConnected, entryPoint: "accounts_page" });

    // Exactly what the callback page broadcasts once `window.opener` is null:
    // the params, plus the nonce the modal left in localStorage for it.
    const nonce = readOAuthPopupNonce(MSG_TYPE);
    const popupSide = new BroadcastChannel(OAUTH_CONNECT_CHANNEL);
    const claims: unknown[] = [];
    popupSide.addEventListener("message", (event) => claims.push(event.data));
    popupSide.postMessage({
      kind: "callback",
      type: MSG_TYPE,
      nonce,
      code: "coop-code",
      state: "coop-state",
      error: null,
    });

    await waitFor(() => expect(onConnected).toHaveBeenCalledTimes(1));
    // The claim is what stops the popup spending the single-use code itself.
    expect(claims).toContainEqual({ kind: "claim", type: MSG_TYPE, nonce });
    expect(await requests.count(X_CALLBACK)).toBe(1);
    const [exchange] = await requests.matching(X_CALLBACK);
    expect(exchange.jsonBody).toEqual({
      code: "coop-code",
      state: "coop-state",
      entry_point: "accounts_page",
    });
    popupSide.close();
  });

  it("exchanges once when both channels deliver the same answer", async () => {
    const requests = captureRequests();
    const onConnected = vi.fn();
    await startXConnect({ onConnected });

    const nonce = readOAuthPopupNonce(MSG_TYPE);
    const popupSide = new BroadcastChannel(OAUTH_CONNECT_CHANNEL);
    await act(async () => {
      postCallbackMessage(MSG_TYPE, { code: "dup-code", state: "dup-state" });
      popupSide.postMessage({
        kind: "callback",
        type: MSG_TYPE,
        nonce,
        code: "dup-code",
        state: "dup-state",
      });
    });

    await waitFor(() => expect(onConnected).toHaveBeenCalledTimes(1));
    // A replay of a spent code fails at X and reads as "connect is broken".
    expect(await requests.count(X_CALLBACK)).toBe(1);
    popupSide.close();
  });

  it.each([
    ["the one the popup connected, not the network's first", "conn-b", ["conn-b"]],
    ["none when the list lacks it: the open lists read again", "conn-gone", []],
  ])("two accounts of the network: %s", async (_case, connectionId, connected) => {
    const onConnected = vi.fn();
    const onOpenChange = vi.fn();
    const changed = vi.fn();
    window.addEventListener(CONNECTORS_CHANGED_EVENT, changed);
    server.use(
      http.get(api("/api/accounts"), () =>
        HttpResponse.json({ connectors: [{ id: "conn-a", platform: "x" }, { id: "conn-b", platform: "x" }] }),
      ),
    );
    await startXConnect({ onConnected, onOpenChange });

    const popupSide = new BroadcastChannel(OAUTH_CONNECT_CHANNEL);
    popupSide.postMessage({
      kind: "done", type: MSG_TYPE, nonce: readOAuthPopupNonce(MSG_TYPE), connection_id: connectionId,
    });

    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
    await waitFor(() => expect(connected.length ? onConnected : changed).toHaveBeenCalled());
    expect(onConnected.mock.calls.map(([connection]) => connection.id)).toEqual(connected);
    window.removeEventListener(CONNECTORS_CHANGED_EVENT, changed);
    popupSide.close();
  });

  it("settles when the popup spent the code itself instead of spinning", async () => {
    const requests = captureRequests();
    const onConnected = vi.fn();
    const onOpenChange = vi.fn();
    server.use(
      http.get(api("/api/accounts"), () =>
        HttpResponse.json({ connectors: [{ id: "conn-x", platform: "x" }] }),
      ),
    );
    await startXConnect({ onConnected, onOpenChange });

    // The claim lost the race (a busy opener, or a marker a retry overwrote),
    // so the callback page finished the connect and says so.
    const nonce = readOAuthPopupNonce(MSG_TYPE);
    const popupSide = new BroadcastChannel(OAUTH_CONNECT_CHANNEL);
    popupSide.postMessage({ kind: "done", type: MSG_TYPE, nonce });

    await waitFor(() => expect(onConnected).toHaveBeenCalledTimes(1));
    expect(onConnected.mock.calls[0][0]).toMatchObject({ id: "conn-x" });
    expect(onOpenChange).toHaveBeenCalledWith(false);
    // The code is already spent; a second exchange would fail the connect.
    expect(await requests.count(X_CALLBACK)).toBe(0);
    popupSide.close();
  });

  it("ignores a `done` from another tab's attempt", async () => {
    const onConnected = vi.fn();
    await startXConnect({ onConnected });

    const popupSide = new BroadcastChannel(OAUTH_CONNECT_CHANNEL);
    popupSide.postMessage({ kind: "done", type: MSG_TYPE, nonce: "not-ours" });
    await new Promise((resolve) => setTimeout(resolve, 100));

    expect(onConnected).not.toHaveBeenCalled();
    popupSide.close();
  });

  it("ignores a broadcast meant for another tab's attempt", async () => {
    const requests = captureRequests();
    const onConnected = vi.fn();
    await startXConnect({ onConnected });

    const popupSide = new BroadcastChannel(OAUTH_CONNECT_CHANNEL);
    popupSide.postMessage({
      kind: "callback",
      type: MSG_TYPE,
      nonce: "some-other-tabs-attempt",
      code: "not-ours",
      state: "not-ours",
    });
    await new Promise((resolve) => setTimeout(resolve, 100));

    expect(await requests.count(X_CALLBACK)).toBe(0);
    expect(onConnected).not.toHaveBeenCalled();
    popupSide.close();
  });
});

describe("the callback page inside a COOP-detached popup", () => {
  // The page refuses to spend a code without a session (no-session guard),
  // so the session is part of the fixture — as in
  // `app/oauth-callbacks.test.tsx`.
  beforeEach(() => localStorage.setItem("auth_token", "test-session"));
  afterEach(() => localStorage.removeItem("auth_token"));

  it("hands the code to the waiting modal and never spends it itself", async () => {
    const requests = captureRequests();
    const nonce = markOAuthPopupOpen(MSG_TYPE);
    const openerSide = new BroadcastChannel(OAUTH_CONNECT_CHANNEL);
    openerSide.addEventListener("message", (event) => {
      const data = event.data as { kind?: string; nonce?: string };
      if (data?.kind === "callback" && data.nonce === nonce) {
        openerSide.postMessage({ kind: "claim", type: MSG_TYPE, nonce });
      }
    });
    setSearchParams({ code: "popup-code", state: "popup-state" });

    renderWithProviders(<XCallback />);

    // window.close() does not work from a COOP popup, so it has to say so.
    expect(
      await screen.findByText(/you can close this window/i, undefined, { timeout: 5_000 }),
    ).toBeInTheDocument();
    // THE assertion: a second exchange burns the single-use code and fails the
    // connect the opener is already completing.
    expect(await requests.count(X_CALLBACK)).toBe(0);
    openerSide.close();
  });

  it("finishes the connect itself when nothing claims it, and says so", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const requests = captureRequests();
    const nonce = markOAuthPopupOpen(MSG_TYPE);
    const openerSide = new BroadcastChannel(OAUTH_CONNECT_CHANNEL);
    const heard: unknown[] = [];
    openerSide.addEventListener("message", (event) => heard.push(event.data));
    setSearchParams({ code: "lonely-code", state: "lonely-state" });

    renderWithProviders(<XCallback />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(CLAIM_WAIT_MS);
    });

    await waitFor(async () => expect(await requests.count(X_CALLBACK)).toBe(1), {
      timeout: 5_000,
    });
    // Without this the modal that opened the popup spins until its stall
    // deadline over an account that is already connected.
    await waitFor(() =>
      expect(heard).toContainEqual({ kind: "done", type: MSG_TYPE, nonce, connection_id: "conn-x" }),
    );
    openerSide.close();
  });

  it("does not wait at all on an ordinary full-page redirect", async () => {
    const requests = captureRequests();
    // No marker: nobody opened a popup, so there is nobody to hand this to.
    setSearchParams({ code: "direct-code", state: "direct-state" });

    renderWithProviders(<XCallback />);

    await waitFor(async () => expect(await requests.count(X_CALLBACK)).toBe(1), {
      timeout: 1_000,
    });
  });
});
