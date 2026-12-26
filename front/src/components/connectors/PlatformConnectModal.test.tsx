/**
 * The connect drawer on Android Chrome, and the Threads relay without `state`.
 *
 * Threads and X from `/accounts` stalled
 * mostly in Chrome on Android: the provider's app holds `handle_all_urls` on
 * its host, claims the authorize page, and the tab never leaves. The drawer now
 * navigates the same tab to the Chrome intent from the tap (a popup cannot
 * carry it), watches for a connection that finished in another tab, and on a
 * stall offers the same live link on the web. Desktop keeps the popup.
 *
 * X on Android now leaves through a GET form submit instead:
 * X's app claims every plain navigation to x.com, never a form submit.
 * The intent path below runs with the form's flag off and the intent's flag
 * explicitly on (it is ON only when explicitly true).
 */
import { delay, http, HttpResponse } from "msw";
import analytics from "@/lib/analytics";
import { toast } from "sonner";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PlatformConnectModal } from "@/components/connectors/PlatformConnectModal";
import { PLATFORM_CONNECT_CONFIG } from "@/components/connectors/platformConnectConfig";
import { ANDROID_CHROME_INTENT_FLAG, ANDROID_FORM_LAUNCH_FLAG } from "@/lib/oauthLaunch";
import {
  OAUTH_CONNECT_CHANNEL,
  clearOAuthPopupMarker,
  readOAuthPopupNonce,
} from "@/lib/oauthConnectChannel";
import { makeThreadsConnector, makeXConnector } from "@/test/factories/connectors";
import { makeUser } from "@/test/factories/user";
import { stubFormSubmit, stubLocation, stubWindowOpen } from "@/test/fakes/browser";
import { api } from "@/test/msw/base";
import { connectorHandlers } from "@/test/msw/handlers";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { act, renderWithProviders, screen, userEvent, waitFor, within } from "@/test/render";
import { renderWithAuth } from "@/test/render/auth";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

vi.setConfig({ testTimeout: 30_000 });

const ANDROID_CHROME =
  "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.6668.100 Mobile Safari/537.36";

const AUTH_URLS: Record<"x" | "threads", string> = {
  x: "https://x.com/i/oauth2/authorize?client_id=c&state=s1",
  threads: "https://www.threads.com/oauth/authorize?client_id=c&state=s1#weblink",
};

afterEach(() => {
  clearOAuthPopupMarker("threads_oauth_callback");
});

/** Prod today: the intent's flag at 0 %, the form's on (undefined). */
function intentKilled() {
  vi.mocked(analytics.isFeatureEnabled).mockImplementation((key: string) =>
    key === ANDROID_CHROME_INTENT_FLAG ? false : undefined,
  );
}

/** The X form launch's kill switch at 0 % and the intent's flag explicitly on:
 *  X takes the intent path again. */
function killFormLaunch() {
  vi.mocked(analytics.isFeatureEnabled).mockImplementation((key: string) =>
    key === ANDROID_FORM_LAUNCH_FLAG ? false : key === ANDROID_CHROME_INTENT_FLAG ? true : undefined,
  );
}

/** Wake this tab as if a minute had passed: past every stall deadline. */
async function wakeAfterStall() {
  vi.spyOn(Date, "now").mockReturnValue(Date.now() + 60_000);
  vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
  await act(async () => {
    document.dispatchEvent(new Event("visibilitychange"));
  });
}

/** Open the drawer on Android Chrome and let its URL prefetch land. */
async function openOnAndroid(
  platform: "x" | "threads",
  props: { onConnected?: () => void; onOpenChange?: () => void } = {},
) {
  const location = stubLocation("http://localhost:3000/accounts");
  const { calls } = stubWindowOpen();
  vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(ANDROID_CHROME);
  const getAuthUrl = vi
    .spyOn(PLATFORM_CONNECT_CONFIG[platform], "getAuthUrl")
    .mockResolvedValue({ auth_url: AUTH_URLS[platform] });
  renderWithProviders(
    <PlatformConnectModal
      platform={platform}
      open
      onOpenChange={props.onOpenChange ?? vi.fn()}
      onConnected={props.onConnected}
      entryPoint="accounts_page"
    />,
  );
  // Prefetched when the drawer opens, so the tap needs no fetch of its own.
  await waitFor(() => expect(getAuthUrl).toHaveBeenCalledTimes(1));
  await act(async () => {});
  return { location, popupCalls: calls, getAuthUrl };
}

it("a reconnect names the channel and says to choose the same one; Bluesky gets its handle filled in", async () => {
  const getAuthUrl = vi.spyOn(PLATFORM_CONNECT_CONFIG.bluesky, "getAuthUrl").mockResolvedValue({ auth_url: "https://bsky.social/oauth" });
  renderWithProviders(
    <PlatformConnectModal
      platform="bluesky"
      open
      onOpenChange={vi.fn()}
      initialHandle={PLATFORM_CONNECT_CONFIG.bluesky.reconnectHandle?.("me.example.com")}
      reconnecting={{ platform: "bluesky", platform_username: "me.example.com", platform_display_name: "Me" }}
    />,
  );
  const drawer = await screen.findByRole("dialog");
  expect(drawer).toHaveTextContent("Reconnect @me.example.com");
  expect(drawer).toHaveTextContent("Make sure you choose @me.example.com on Bluesky.");
  expect(within(drawer).getByRole("textbox")).toHaveValue("me.example.com");
  getAuthUrl.mockRestore();
});

describe.each(["x", "threads"] as const)("on Android Chrome, %s (intent path)", (platform) => {
  const label = PLATFORM_CONNECT_CONFIG[platform].label;
  beforeEach(killFormLaunch);

  it("navigates this tab to the Chrome intent from the tap, with no popup and no fetch", async () => {
    const { location, popupCalls, getAuthUrl } = await openOnAndroid(platform);
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: `Connect with ${label}` }));

    const launched = location.assign.mock.calls[0]?.[0] as string;
    expect(launched).toMatch(/^intent:\/\/.*#Intent;scheme=https;package=com\.android\.chrome;/);
    expect(launched).toContain("state%3Ds1"); // the fallback carries the whole URL
    expect(popupCalls).toHaveLength(0);
    expect(getAuthUrl).toHaveBeenCalledTimes(1);
    // The tab leaves this page, so its callback is told to come back to it.
    expect(sessionStorage.getItem("postory_oauth_return_path")).toBe("/accounts");
    expect(analytics.capture).toHaveBeenCalledWith(
      "oauth_connect_started",
      expect.objectContaining({
        platform,
        entry_point: "accounts_page",
        launch: "intent_chrome",
        same_tab: true,
        prefetched: true,
      }),
    );
  });

  it("offers the same live link on the web when the app claimed the page", async () => {
    const { location } = await openOnAndroid(platform);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: `Connect with ${label}` }));
    const launched = location.assign.mock.calls[0]?.[0] as string;

    await wakeAfterStall();

    const stalled = await screen.findByTestId("platform-connect-stalled"); // a tick after the wake under load
    expect(within(stalled).getByTestId("browser-handoff-panel")).toHaveAttribute(
      "data-mode",
      "app-opened",
    );
    expect(
      within(stalled).getByText(`${label} opened its app instead of the sign-in page`),
    ).toBeInTheDocument();
    expect(within(stalled).getByTestId("handoff-continue-in-chrome")).toHaveAttribute(
      "href",
      launched,
    );
    // The raw authorize URL is offered only inside the intent, never to copy.
    expect(within(stalled).queryByTestId("handoff-copy-auth-link")).toBeNull();
    expect(within(stalled).getByTestId("handoff-copy-secure-link")).toBeInTheDocument();
    // The provider's login page is what its app claims: not offered here.
    expect(screen.queryByRole("button", { name: `Sign in to ${label} first` })).toBeNull();
    await waitFor(() =>
      expect(analytics.capture).toHaveBeenCalledWith(
        "oauth_connect_stalled",
        expect.objectContaining({ platform, launch: "intent_chrome" }),
      ),
    );
  });

  it("with the intent killed, Try again on the app-opened stall is a fresh attempt", async () => {
    // Flag at 0 %: no same-tab intent, so the drawer keeps the popup.
    vi.mocked(analytics.isFeatureEnabled).mockReturnValue(false);
    stubLocation("http://localhost:3000/accounts");
    const { calls } = stubWindowOpen();
    vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(ANDROID_CHROME);
    const getAuthUrl = vi
      .spyOn(PLATFORM_CONNECT_CONFIG[platform], "getAuthUrl")
      .mockResolvedValue({ auth_url: AUTH_URLS[platform] });
    renderWithProviders(
      <PlatformConnectModal platform={platform} open onOpenChange={vi.fn()} entryPoint="accounts_page" />,
    );
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: `Connect with ${label}` }));
    await waitFor(() => expect(calls).toHaveLength(1));

    await wakeAfterStall();
    const stalled = await screen.findByTestId("platform-connect-stalled"); // a tick after the wake under load
    expect(within(stalled).getByTestId("browser-handoff-panel")).toHaveAttribute("data-mode", "app-opened");
    expect(within(stalled).queryByTestId("handoff-continue-in-chrome")).toBeNull();
    expect(within(stalled).getByTestId("handoff-open-by-default")).toBeInTheDocument();

    await user.click(within(stalled).getByRole("button", { name: "Try again" }));

    await waitFor(() => expect(calls).toHaveLength(2));
    expect(getAuthUrl).toHaveBeenCalledTimes(2);
    expect(screen.queryByTestId("platform-connect-stalled")).toBeNull();
  });

  it("finishes when the new connection appears from another tab", async () => {
    let connectors: Array<{ id: string; platform: string }> = [{ id: "old", platform }];
    let reads = 0;
    server.use(
      http.get(api("/api/accounts"), () => {
        reads += 1;
        return HttpResponse.json({ connectors });
      }),
    );
    const onConnected = vi.fn();
    const onOpenChange = vi.fn();
    await openOnAndroid(platform, { onConnected, onOpenChange });
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: `Connect with ${label}` }));
    await waitFor(() => expect(reads).toBeGreaterThanOrEqual(1)); // the baseline

    connectors = [...connectors, { id: "new", platform }];
    await act(async () => {
      window.dispatchEvent(new Event("focus"));
    });

    await waitFor(() =>
      expect(onConnected).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ id: "new" })),
    );
    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(analytics.capture).toHaveBeenCalledWith(
      "oauth_connect_completed",
      expect.objectContaining({ platform, finished_in: "other_tab", launch: "intent_chrome" }),
    );
  });
});

describe("on Android Chrome, the app switch loses the first account read", () => {
  beforeEach(killFormLaunch);

  it("Threads: the stall's reads fail too, and the next one finds the account beside an older one", async () => {
    const connectedAt = new Date(Date.now() + 5_000).toISOString();
    let answer: "never" | "fails" | "list" = "never";
    let reads = 0;
    server.use(
      http.get(api("/api/accounts"), async () => {
        reads += 1;
        if (answer === "never") await delay("infinite");
        if (answer === "fails") return HttpResponse.json({}, { status: 500 });
        return HttpResponse.json({
          connectors: [makeThreadsConnector({ id: "old" }), makeThreadsConnector({ id: "new", connected_at: connectedAt })],
          total: 2,
        });
      }),
    );
    const onConnected = vi.fn();
    await openOnAndroid("threads", { onConnected });
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Connect with Threads" }));
    await waitFor(() => expect(reads).toBe(1));

    answer = "fails";
    await wakeAfterStall();
    await screen.findByTestId("platform-connect-stalled");
    await waitFor(() => expect(reads).toBeGreaterThanOrEqual(3)); // the watch's and the stall's own
    await waitFor(() =>
      expect(analytics.capture).toHaveBeenCalledWith("oauth_connect_stalled", expect.anything()),
    );
    expect(onConnected).not.toHaveBeenCalled();

    answer = "list";
    await act(async () => {
      window.dispatchEvent(new Event("focus"));
    });

    await waitFor(() =>
      expect(onConnected).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ id: "new" })),
    );
  });
});

describe.each(["x", "threads"] as const)("on Android Chrome, a nonce-less `done` for %s", (platform) => {
  beforeEach(killFormLaunch);
  it("settles the drawer and is reported as another tab's, not a popup's", async () => {
    const onOpenChange = vi.fn();
    await openOnAndroid(platform, { onOpenChange });
    const user = userEvent.setup();
    await user.click(
      screen.getByRole("button", { name: `Connect with ${PLATFORM_CONNECT_CONFIG[platform].label}` }),
    );

    // A callback page that spent the code itself with no popup marker to read.
    const otherTab = new BroadcastChannel(OAUTH_CONNECT_CHANNEL);
    otherTab.postMessage({ kind: "done", type: PLATFORM_CONNECT_CONFIG[platform].messageType, nonce: null });

    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
    expect(analytics.capture).toHaveBeenCalledWith(
      "oauth_connect_completed",
      expect.objectContaining({ platform, finished_in: "other_tab", launch: "intent_chrome" }),
    );
    otherTab.close();
  });
});

describe("on Android, X through the form submit", () => {
  it("submits a GET form to X's authorize page in this tab: no popup, no intent, no location.assign", async () => {
    const { submitted } = stubFormSubmit();
    const { location, popupCalls, getAuthUrl } = await openOnAndroid("x");
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: "Connect with X" }));

    expect(submitted).toHaveLength(1);
    expect(submitted[0]).toMatchObject({
      method: "get",
      action: "https://x.com/i/oauth2/authorize",
      fields: [
        ["client_id", "c"],
        ["state", "s1"],
      ],
    });
    expect(location.assign).not.toHaveBeenCalled();
    expect(popupCalls).toHaveLength(0);
    expect(getAuthUrl).toHaveBeenCalledTimes(1);
    expect(sessionStorage.getItem("postory_oauth_return_path")).toBe("/accounts");
    expect(analytics.capture).toHaveBeenCalledWith(
      "oauth_connect_started",
      expect.objectContaining({
        platform: "x",
        entry_point: "accounts_page",
        launch: "form",
        same_tab: true,
        prefetched: true,
      }),
    );
  });

  it("submits from an awaited URL when the tap beats the prefetch", async () => {
    const { submitted } = stubFormSubmit();
    stubLocation("http://localhost:3000/accounts");
    const { calls } = stubWindowOpen();
    vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(ANDROID_CHROME);
    let resolveUrl: (value: { auth_url: string }) => void = () => {};
    vi.spyOn(PLATFORM_CONNECT_CONFIG.x, "getAuthUrl").mockImplementation(
      () => new Promise((resolve) => (resolveUrl = resolve)),
    );
    renderWithProviders(
      <PlatformConnectModal platform="x" open onOpenChange={vi.fn()} entryPoint="accounts_page" />,
    );
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Connect with X" }));
    expect(submitted).toHaveLength(0);

    await act(async () => resolveUrl({ auth_url: AUTH_URLS.x }));

    await waitFor(() => expect(submitted).toHaveLength(1));
    expect(calls).toHaveLength(0);
    expect(analytics.capture).toHaveBeenCalledWith(
      "oauth_connect_started",
      expect.objectContaining({ platform: "x", launch: "form", prefetched: false }),
    );
  });

  it("a stall shows the app-opened panel, and the raw authorize URL is nowhere in the page", async () => {
    intentKilled();
    stubFormSubmit();
    await openOnAndroid("x");
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Connect with X" }));

    await wakeAfterStall();

    const stalled = await screen.findByTestId("platform-connect-stalled"); // a tick after the wake under load
    expect(within(stalled).getByTestId("browser-handoff-panel")).toHaveAttribute("data-mode", "app-opened");
    expect(within(stalled).getByTestId("handoff-copy-secure-link")).toBeInTheDocument();
    expect(within(stalled).queryByTestId("handoff-copy-auth-link")).toBeNull();
    const html = stalled.innerHTML;
    expect(html).not.toContain("oauth2/authorize");
    expect(html).not.toContain("state=s1");
    await waitFor(() =>
      expect(analytics.capture).toHaveBeenCalledWith(
        "oauth_connect_stalled",
        expect.objectContaining({ platform: "x", launch: "form" }),
      ),
    );
  });

  it("a wake after pagehide (Back from X) is a return: no app-opened panel", async () => {
    intentKilled();
    stubFormSubmit();
    await openOnAndroid("x");
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Connect with X" }));

    act(() => {
      window.dispatchEvent(new Event("pagehide"));
    });
    await wakeAfterStall();

    expect(screen.queryByTestId("browser-handoff-panel")).toBeNull();
    await waitFor(() =>
      expect(analytics.capture).toHaveBeenCalledWith(
        "oauth_connect_stalled",
        expect.objectContaining({ platform: "x", reason: "returned_without_result" }),
      ),
    );
  });

  it("the bfcache restore after that Back keeps the stall help (pageshow after visibilitychange)", async () => {
    intentKilled();
    stubFormSubmit();
    const { getAuthUrl } = await openOnAndroid("x");
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Connect with X" }));

    act(() => {
      window.dispatchEvent(new Event("pagehide"));
    });
    await wakeAfterStall();
    await waitFor(() => expect(getAuthUrl).toHaveBeenCalledTimes(2));
    await act(async () => {
      window.dispatchEvent(new Event("pageshow"));
    });

    const help = screen.getByTestId("connect-stalled-help");
    expect(help).toHaveAttribute("data-variant", "android_login");
    // The stall already holds the retry's URL: the restore fetches no other.
    expect(getAuthUrl).toHaveBeenCalledTimes(2);
    await user.click(within(help).getByRole("button", { name: "Try again" }));
    expect(analytics.capture).toHaveBeenCalledWith(
      "oauth_connect_started",
      expect.objectContaining({ platform: "x", launch: "form", prefetched: true }),
    );
  });
});

describe("on desktop", () => {
  it("X keeps the popup: no form, no prefetch before the tap", async () => {
    const { submitted } = stubFormSubmit();
    const { popup, calls } = stubWindowOpen();
    vi.spyOn(PLATFORM_CONNECT_CONFIG.x, "getAuthUrl").mockResolvedValue({ auth_url: AUTH_URLS.x });
    const user = userEvent.setup();
    renderWithProviders(<PlatformConnectModal platform="x" open onOpenChange={vi.fn()} />);
    await act(async () => {});
    expect(PLATFORM_CONNECT_CONFIG.x.getAuthUrl).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Connect with X" }));

    await waitFor(() => expect(popup.document.write).toHaveBeenCalled());
    expect(calls[0][0]).toBe("about:blank");
    expect(submitted).toHaveLength(0);
    expect(analytics.capture).toHaveBeenCalledWith(
      "oauth_connect_started",
      expect.objectContaining({ platform: "x", popup_blocked: false, launch: "popup" }),
    );
  });

  it("keeps the popup and fetches the URL on the tap, not before", async () => {
    const { popup, calls } = stubWindowOpen();
    const requests = captureRequests();
    const user = userEvent.setup();
    renderWithProviders(<PlatformConnectModal platform="threads" open onOpenChange={vi.fn()} />);
    await act(async () => {});
    expect(await requests.count("/api/accounts/threads/auth-url")).toBe(0);

    await user.click(screen.getByRole("button", { name: "Connect with Threads" }));

    await waitFor(() => expect(popup.document.write).toHaveBeenCalled());
    expect(calls[0][0]).toBe("about:blank");
    expect(analytics.capture).toHaveBeenCalledWith(
      "oauth_connect_started",
      expect.objectContaining({ platform: "threads", popup_blocked: false, launch: "popup" }),
    );
  });
});

/**
 * X keeps "Authorize app" disabled until "I trust this app" is ticked; users who
 * miss it never come back. The drawer says so beside Connect.
 */
describe.each(["x", "threads", "bluesky"] as const)("the trust hint beside Connect, %s", (platform) => {
  it(platform === "x" ? "is shown for X" : "is absent", async () => {
    renderWithProviders(<PlatformConnectModal platform={platform} open onOpenChange={vi.fn()} />);
    await act(async () => {});
    const hint = screen.queryByTestId("x-trust-hint");
    if (platform === "x") {
      expect(hint).toHaveTextContent(/^On X, tick “I trust this app” to enable Authorize\.$/);
    } else {
      expect(hint).toBeNull();
      expect(screen.queryByText(/I trust this app/)).toBeNull();
    }
  });
});

describe.each(["youtube", "google_business", "x"] as const)("the Connect button's branding, %s", (platform) => {
  it(platform === "x" ? "is the app's own" : "is Google's sign-in button", async () => {
    renderWithProviders(<PlatformConnectModal platform={platform} open onOpenChange={vi.fn()} />);
    await act(async () => {});
    const submit = screen.getByTestId("platform-connect-submit");
    if (platform === "x") {
      expect(submit).not.toHaveAttribute("data-brand");
      expect(submit.querySelector("img")).toBeNull();
    } else {
      // Google's branding for a Google consent: its "G" and "Continue with Google".
      expect(submit).toHaveAttribute("data-brand", "google");
      expect(submit.querySelector("img")).toHaveAttribute("src", "/icons/google-color.svg");
      expect(submit).toHaveTextContent(/^Continue with Google$/);
    }
  });
});

// YouTube API Developer Policies III.A: its terms and Google's privacy policy, in the drawer.
it.each([["youtube", true], ["google_business", false]] as const)("%s: the network's terms are linked: %s", async (platform, linked) => {
  renderWithProviders(<PlatformConnectModal platform={platform} open onOpenChange={vi.fn()} />);
  await act(async () => {});
  const terms = screen.queryByRole("link", { name: "YouTube Terms of Service" });
  if (!linked) return expect(terms).toBeNull();
  expect(terms).toHaveAttribute("href", "https://www.youtube.com/t/terms");
  expect(screen.getByRole("link", { name: "Google Privacy Policy" })).toHaveAttribute("href", "https://policies.google.com/privacy");
});

/**
 * A stall in a regular browser. Prod, Oct 2026: a user in desktop Chrome tried
 * X 11 times; X's authorize page said "Something went wrong — You weren't able
 * to give access to the App" and never redirected back. The drawer told him to
 * "Open Postory in Safari or Chrome" — he was in Chrome.
 */
describe.each(["x", "threads"] as const)("a stall in a regular desktop browser, %s", (platform) => {
  const config = PLATFORM_CONNECT_CONFIG[platform];

  it("says what to do on the provider's page, with retry and provider sign-in, not the handoff", async () => {
    const { popup, calls } = stubWindowOpen();
    vi.spyOn(config, "getAuthUrl").mockResolvedValue({ auth_url: AUTH_URLS[platform] });
    const user = userEvent.setup();
    renderWithProviders(
      <PlatformConnectModal platform={platform} open onOpenChange={vi.fn()} entryPoint="accounts_page" />,
    );
    await user.click(screen.getByRole("button", { name: `Connect with ${config.label}` }));
    await waitFor(() => expect(popup.document.write).toHaveBeenCalled());

    await wakeAfterStall();

    const stalled = await screen.findByTestId("platform-connect-stalled"); // a tick after the wake under load
    expect(within(stalled).getByTestId("connect-stalled-help")).toBeInTheDocument();
    expect(within(stalled).queryByTestId("browser-handoff-panel")).toBeNull();
    expect(within(stalled).queryByText(/Open Postory in Safari or Chrome/)).toBeNull();
    expect(within(stalled).getByText(`${config.label} didn’t finish connecting`)).toBeInTheDocument();
    expect(
      within(stalled).getByText(
        platform === "x"
          ? "X didn’t send you back to Postory. These steps usually fix it:"
          : "If Threads asks how to create an account, choose the small “Log in” under the buttons and use your Instagram username and password. No password? Reset it in the Instagram app first.",
      ),
    ).toBeInTheDocument();
    // X keeps "Authorize app" greyed out until "I trust this app" is ticked:
    // that is X's first step; the other platforms keep their three.
    const steps = within(stalled).getAllByRole("listitem").map((li) => li.textContent);
    if (platform === "x") {
      expect(steps).toEqual([
        "On X’s page, tick “I trust this app”, then press “Authorize app” — it stays greyed out until you do.",
        "Open X and clear any lock, verification or “confirm it’s you” prompt.",
        "Sign out of X, then sign in with only the account you want to connect.",
        "Come back here and press Try again.",
      ]);
    } else {
      expect(steps).toHaveLength(3);
      expect(within(stalled).queryByText(/I trust this app/)).toBeNull();
    }
    expect(screen.queryByTestId("x-trust-hint")).toBeNull();
    expect(analytics.capture).toHaveBeenCalledWith(
      "oauth_connect_help_shown",
      expect.objectContaining({ platform, variant: "default" }),
    );
    // One provider sign-in button, inside the panel.
    expect(screen.getAllByRole("button", { name: `Sign in to ${config.label} first` })).toHaveLength(1);

    await user.click(within(stalled).getByRole("button", { name: `Sign in to ${config.label} first` }));
    expect(calls.at(-1)).toEqual([config.loginUrl, "_blank"]);

    const before = calls.length;
    await user.click(within(stalled).getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(calls.length).toBe(before + 1));
    expect(calls.at(-1)?.[0]).toBe("about:blank");
    expect(screen.queryByTestId("platform-connect-stalled")).toBeNull();
  });
});

/**
 * iOS: the popup is a tab of its own and spends the code itself
 * while this one is frozen; the wake runs the stall clock before the popup's
 * queued `done` arrives. A connect that finished is no stall.
 */
describe("this tab wakes after the popup's tab connected X", () => {
  const callsOf = (name: string) =>
    vi.mocked(analytics.capture).mock.calls.filter(([event]) => event === name);
  const stalledCalls = () => callsOf("oauth_connect_stalled");
  const completedCalls = () => callsOf("oauth_connect_completed");

  async function launchPopup(onConnected = vi.fn()) {
    const { popup } = stubWindowOpen();
    vi.spyOn(PLATFORM_CONNECT_CONFIG.x, "getAuthUrl").mockResolvedValue({ auth_url: AUTH_URLS.x });
    const user = userEvent.setup();
    renderWithProviders(
      <PlatformConnectModal platform="x" open onOpenChange={vi.fn()} onConnected={onConnected} entryPoint="followers" />,
    );
    await user.click(screen.getByRole("button", { name: "Connect with X" }));
    await waitFor(() => expect(popup.document.write).toHaveBeenCalled());
    return onConnected;
  }

  const settle = () => act(async () => void (await new Promise((resolve) => setTimeout(resolve, 50))));

  it("a reconnect, the popup's `done` right behind the wake: a completed connect, no stall event", async () => {
    // The row is an old one, so only the `done` tells; it lands before any read answers.
    server.use(
      http.get(api("/api/accounts"), async () => {
        await delay(30);
        return HttpResponse.json({ connectors: [makeXConnector()], total: 1 });
      }),
    );
    await launchPopup();
    const nonce = readOAuthPopupNonce("x_oauth_callback");

    await wakeAfterStall();
    const popupTab = new BroadcastChannel(OAUTH_CONNECT_CHANNEL);
    popupTab.postMessage({ kind: "done", type: "x_oauth_callback", nonce });

    await waitFor(() => expect(completedCalls()).toHaveLength(1));
    await settle();
    expect(stalledCalls()).toHaveLength(0);
    popupTab.close();
  });

  it("no `done`, the account made since the launch: the drawer settles on it, no stall event", async () => {
    const connected = makeXConnector({ connected_at: new Date(Date.now() + 5_000).toISOString() });
    server.use(connectorHandlers([connected])[0]);
    const onConnected = await launchPopup();

    await wakeAfterStall();

    await waitFor(() => expect(onConnected).toHaveBeenCalledTimes(1));
    await settle();
    expect(completedCalls()).toHaveLength(1);
    expect(stalledCalls()).toHaveLength(0);
    expect(screen.queryByTestId("platform-connect-stalled")).toBeNull();
  });

  it.each([
    ["only an older account", () => connectorHandlers([makeXConnector()])[0]],
    ["the read fails", () => http.get(api("/api/accounts"), () => HttpResponse.json({}, { status: 500 }))],
  ])("%s: the help and one stall event with the wake's own clock", async (_case, handler) => {
    server.use(handler());
    await launchPopup();

    await wakeAfterStall();

    expect(screen.getByTestId("platform-connect-stalled")).toBeInTheDocument();
    await waitFor(() => expect(stalledCalls()).toHaveLength(1));
    expect(stalledCalls()[0][1]).toMatchObject({
      platform: "x",
      entry_point: "followers",
      reason: "returned_without_result",
      launch: "popup",
      attempt: 1,
      elapsed_ms: expect.any(Number),
    });
    expect(completedCalls()).toHaveLength(0);
  });
});

describe("a Threads callback relayed without state", () => {
  it("parseCallback refuses it as missing_state, before any request", () => {
    expect(
      PLATFORM_CONNECT_CONFIG.threads.parseCallback?.({ type: "threads_oauth_callback", code: "c" }),
    ).toEqual({ ok: false, denied: false, reason: "missing_state" });
    expect(
      PLATFORM_CONNECT_CONFIG.threads.parseCallback?.({ code: "c", state: "s" }),
    ).toMatchObject({ ok: true });
  });

  it("is refused by the waiting drawer: no exchange, the failure toast, a missing_state event, the attempt left running", async () => {
    const { popup } = stubWindowOpen();
    const requests = captureRequests();
    const onConnected = vi.fn();
    const user = userEvent.setup();
    renderWithProviders(
      <PlatformConnectModal platform="threads" open onOpenChange={vi.fn()} onConnected={onConnected} />,
    );
    await user.click(screen.getByRole("button", { name: "Connect with Threads" }));
    await waitFor(() => expect(popup.document.write).toHaveBeenCalled());

    // A crafted `?code=` link opened in another tab: its callback page reads
    // this drawer's popup marker and relays the bare code on the channel.
    const nonce = readOAuthPopupNonce("threads_oauth_callback");
    const crafted = new BroadcastChannel(OAUTH_CONNECT_CHANNEL);
    crafted.postMessage({
      kind: "callback",
      type: "threads_oauth_callback",
      nonce,
      code: "crafted-code",
      state: null,
      error: null,
    });

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        "Threads sign-in could not be verified. Please connect Threads again.",
      ),
    );
    expect(await requests.count("/api/accounts/threads/callback")).toBe(0);
    expect(onConnected).not.toHaveBeenCalled();
    expect(analytics.capture).toHaveBeenCalledWith(
      "oauth_connect_failed",
      expect.objectContaining({ platform: "threads", reason: "missing_state" }),
    );
    expect(analytics.capture).not.toHaveBeenCalledWith("$exception", expect.anything());
    // Harmless to the genuine attempt: its marker stays, the drawer still waits.
    expect(readOAuthPopupNonce("threads_oauth_callback")).toBe(nonce);
    expect(screen.getByTestId("platform-connect-submit")).toBeDisabled();
    crafted.close();
  });
});

// threads_delete is still in Meta's App Review: only an admin or an
// app reviewer is asked for it, so only they see the drawer's "Delete posts" line.
describe("the Threads drawer's Delete posts line", () => {
  it.each([
    ["a user", {}, false],
    ["an app reviewer", { is_app_reviewer: true }, true],
    ["an admin", { is_admin: true }, true],
  ] as const)("for %s: %s", async (_who, fields, shown) => {
    renderWithAuth(<PlatformConnectModal platform="threads" open onOpenChange={vi.fn()} />, {
      user: makeUser(fields),
    });
    await act(async () => {});
    expect(screen.queryByText("Delete posts") !== null).toBe(shown);
    expect(screen.getByText("Publish posts and replies")).toBeInTheDocument();
  });
});
