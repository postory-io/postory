/**
 * The app-opened stall with the Chrome intent killed (flag 0 %):
 * Copy link alone was a dead end, so on Android the panel says how to stop the
 * provider's app claiming the link, offers Try again, and for X the Scan by
 * handle way past connecting.
 *
 * The raw authorize URL is never shown or copied — whoever
 * opens it could finish the connect into this session. Another browser or
 * device gets the secure browser handoff instead (copy, QR), minted once.
 */
import { http, HttpResponse } from "msw";
import analytics from "@/lib/analytics";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { BrowserHandoffPanel } from "@/components/connectors/BrowserHandoffPanel";
import { stubClipboard } from "@/test/fakes/browser";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { renderWithProviders, screen, userEvent, waitFor } from "@/test/render";

const ANDROID_CHROME =
  "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.6668.100 Mobile Safari/537.36";
const IPHONE =
  "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1";
const AUTH_URL = "https://x.com/i/oauth2/authorize?client_id=c&state=s1";

function renderStall(platform: "x" | "threads", onTryHere?: () => void) {
  renderWithProviders(
    <BrowserHandoffPanel
      platform={platform}
      platformLabel={platform === "x" ? "X" : "Threads"}
      surface="accounts"
      entryPoint="accounts_page"
      browser={null}
      onTryHere={onTryHere}
      appOpened={{ authUrl: AUTH_URL }}
    />,
  );
}

describe("app-opened stall, intent killed", () => {
  beforeEach(() => {
    vi.mocked(analytics.isFeatureEnabled).mockReturnValue(false);
  });

  it("on Android X: the Open by default tip, Try again calling onTryHere", async () => {
    vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(ANDROID_CHROME);
    const onTryHere = vi.fn();
    renderStall("x", onTryHere);

    expect(screen.queryByTestId("handoff-continue-in-chrome")).toBeNull();
    expect(screen.queryByTestId("handoff-copy-auth-link")).toBeNull();
    expect(screen.getByTestId("handoff-copy-secure-link")).toBeInTheDocument();
    expect(
      screen.getByText(
        "Keeps opening the X app? On your phone: Settings → Apps → X → Open by default → turn off “Open supported links”, then press Try again.",
      ),
    ).toBeInTheDocument();

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(onTryHere).toHaveBeenCalledTimes(1);
    expect(analytics.capture).toHaveBeenCalledWith(
      "oauth_connect_recovery",
      expect.objectContaining({ platform: "x", action: "try_again_app_opened" }),
    );
  });

  it("on Android Threads: Try again", () => {
    vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(ANDROID_CHROME);
    renderStall("threads", vi.fn());

    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("off Android: no tip", () => {
    vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(IPHONE);
    renderStall("x", vi.fn());
    expect(screen.queryByTestId("handoff-open-by-default")).toBeNull();
  });

  it("on Android with no onTryHere, no tip", () => {
    vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(ANDROID_CHROME);
    renderStall("x");
    expect(screen.queryByTestId("handoff-open-by-default")).toBeNull();
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });
});

describe("app-opened stall — the secure handoff instead of the raw link", () => {
  beforeEach(() => {
    vi.mocked(analytics.isFeatureEnabled).mockReturnValue(false);
    vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(ANDROID_CHROME);
  });

  function handoffServer(fail = false) {
    const minted: unknown[] = [];
    server.use(
      http.post(api("/api/auth/browser-handoff"), async ({ request }) => {
        minted.push(await request.json());
        if (fail) return HttpResponse.json({ detail: "nope" }, { status: 500 });
        return HttpResponse.json({
          handoff_token: "tok-1",
          expires_in: 600,
          destination: "/accounts?connect=x",
        });
      }),
    );
    return minted;
  }

  const HANDOFF = "http://localhost:3000/browser-handoff#token=tok-1";

  it("renders the authorize URL nowhere: no text, href or value carries it", () => {
    renderStall("x", vi.fn());
    const panel = screen.getByTestId("browser-handoff-panel");
    expect(panel.innerHTML).not.toContain("oauth2/authorize");
    expect(panel.innerHTML).not.toContain("state=s1");
    expect(screen.queryByText("Copy link")).toBeNull();
  });

  it("Copy secure link mints a handoff for this surface and copies it, never the authorize URL", async () => {
    const minted = handoffServer();
    renderStall("x", vi.fn());
    // After setup: user-event installs its own clipboard.
    const user = userEvent.setup();
    const { writeText } = stubClipboard();

    await user.click(screen.getByTestId("handoff-copy-secure-link"));

    await waitFor(() => expect(writeText).toHaveBeenCalledExactlyOnceWith(HANDOFF));
    expect(await screen.findByText("Link copied")).toBeInTheDocument();
    expect(minted).toEqual([{ surface: "accounts", platform: "x" }]);
    expect(analytics.capture).toHaveBeenCalledWith(
      "oauth_browser_handoff_created",
      expect.objectContaining({ platform: "x", expires_in: 600, via: "copy" }),
    );
    expect(analytics.capture).toHaveBeenCalledWith(
      "oauth_browser_handoff_copied",
      expect.objectContaining({ platform: "x" }),
    );
  });

  it("the QR code is minted on tap, shows the expiry, is kept out of capture, and shares one handoff with copy", async () => {
    const minted = handoffServer();
    renderStall("x", vi.fn());
    // After setup: user-event installs its own clipboard.
    const user = userEvent.setup();
    const { writeText } = stubClipboard();
    expect(screen.queryByTestId("handoff-qr")).toBeNull();
    expect(minted).toHaveLength(0); // nothing minted until asked

    await user.click(screen.getByTestId("handoff-show-qr"));

    const qr = await screen.findByTestId("handoff-qr");
    expect(qr).toHaveClass("ph-no-capture");
    await waitFor(() => expect(qr.querySelector("svg")).not.toBeNull());
    expect(
      screen.getByText(
        "Scan it with your computer, tablet or another phone to connect there — it signs you in once and expires in 10 minutes.",
      ),
    ).toBeInTheDocument();

    await user.click(screen.getByTestId("handoff-copy-secure-link"));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(HANDOFF));
    expect(minted).toHaveLength(1);
    expect(analytics.capture).toHaveBeenCalledWith(
      "oauth_connect_recovery",
      expect.objectContaining({ platform: "x", action: "handoff_qr" }),
    );
  });

  it("a failed mint says so and can be retried", async () => {
    const minted = handoffServer(true);
    renderStall("x", vi.fn());
    const user = userEvent.setup();

    await user.click(screen.getByTestId("handoff-show-qr"));

    expect(await screen.findByText("We couldn’t create a secure link. Please try again.")).toBeInTheDocument();
    expect(screen.queryByTestId("handoff-qr")).toBeNull();
    expect(analytics.capture).toHaveBeenCalledWith(
      "oauth_browser_handoff_failed",
      expect.objectContaining({ reason: "create_link", via: "qr" }),
    );
    await user.click(screen.getByTestId("handoff-show-qr"));
    await waitFor(() => expect(minted.length).toBeGreaterThanOrEqual(2));
  });
});
