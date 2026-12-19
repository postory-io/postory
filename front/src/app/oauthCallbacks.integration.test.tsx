/**
 * The OAuth callback pages, driven through one shared matrix.
 *
 * WHY A MATRIX: an OAuth `code` is SINGLE USE. Every one of these pages can burn
 * it in a way the user reads as "connecting failed" on a flow that actually
 * succeeded:
 *   - the popup branch calling the API instead of handing the code to the opener
 *     (both windows then race for the same code, one of them loses);
 *   - React's double-invoked effect POSTing the code twice;
 *   - `postMessage(payload, "*")` handing an authorization code to whatever
 *     site happens to own the opener.
 * Those are the same three mistakes in five files written months apart, so the
 * only useful test is the one that asks all five the same questions.
 *
 * The connector service is the seam: it is §25's subject, and mocking it is what
 * lets "was the code sent anywhere?" be a hard assertion rather than a guess.
 */
import { cleanup, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mockRouter, setSearchParams } from "@/test/setup";
import { stubLocation } from "@/test/fakes/browser";

const svc = vi.hoisted(() => ({
  connectX: vi.fn(),
  connectTikTok: vi.fn(),
  connectPinterest: vi.fn(),
  connectYouTube: vi.fn(),
  connectThreads: vi.fn(),
  connectLinkedIn: vi.fn(),
  connectBluesky: vi.fn(),
  consumeOAuthEntryPoint: vi.fn(),
  consumeOAuthReturnPath: vi.fn(),
}));
vi.mock("@/services/connectors", async (orig) => ({ ...(await orig<typeof import("@/services/connectors")>()), ...svc }));
vi.mock("@/services/pinterest", async (orig) => ({ ...(await orig<typeof import("@/services/pinterest")>()), connectPinterest: svc.connectPinterest }));
vi.mock("@/services/youtube", async (orig) => ({ ...(await orig<typeof import("@/services/youtube")>()), connectYouTube: svc.connectYouTube }));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

import { toast } from "sonner";
import { ApiError } from "@/services/api";

import TikTokCallback from "@/app/[lang]/accounts/tiktok/callback/page";
import PinterestCallback from "@/app/[lang]/accounts/pinterest/callback/page";
import YouTubeCallback from "@/app/[lang]/accounts/youtube/callback/page";
import XCallback from "@/app/[lang]/accounts/x/callback/page";
import ThreadsCallback from "@/app/[lang]/accounts/threads/callback/page";
import LinkedInCallbackPage from "@/app/[lang]/accounts/linkedin/callback/page";
import { IntlWrapper, renderWithProviders as render } from "@/test/render";
import InsightsCallbackPage from "@/app/[lang]/(protected)/accounts/insights/callback/page";
import BlueskyCallback from "@/app/[lang]/accounts/bluesky/callback/page";

/** LinkedIn's page speaks through react-intl: the real provider and en.json. */
/** The insights page names itself through react-intl too. */
function InsightsCallback() {
  return (
    <IntlWrapper>
      <InsightsCallbackPage />
    </IntlWrapper>
  );
}

function LinkedInCallback() {
  return (
    <IntlWrapper>
      <LinkedInCallbackPage />
    </IntlWrapper>
  );
}

const ENTRY = "connect_modal";

interface CallbackSpec {
  id: string;
  Page: () => React.ReactNode;
  /** `null` = this page has no popup branch at all. */
  messageType: string | null;
  connect: ReturnType<typeof vi.fn>;
  /** Query string of a successful redirect back from the provider. */
  success: Record<string, string>;
  /** Arguments the connector must receive for that redirect. */
  expectedArgs: unknown[];
}

const CALLBACKS: CallbackSpec[] = [
  {
    id: "tiktok",
    Page: () => <IntlWrapper><TikTokCallback /></IntlWrapper>,
    messageType: "tiktok_oauth_callback",
    connect: svc.connectTikTok,
    success: { code: "auth-code", state: "st" },
    expectedArgs: ["auth-code", "st", ENTRY],
  },
  {
    id: "pinterest",
    Page: () => <IntlWrapper><PinterestCallback /></IntlWrapper>,
    messageType: "pinterest_oauth_callback",
    connect: svc.connectPinterest,
    success: { code: "auth-code", state: "st" },
    expectedArgs: ["auth-code", "st", ENTRY],
  },
  {
    id: "youtube",
    Page: () => <IntlWrapper><YouTubeCallback /></IntlWrapper>,
    messageType: "youtube_oauth_callback",
    connect: svc.connectYouTube,
    success: { code: "auth-code", state: "st" },
    expectedArgs: ["auth-code", "st", ENTRY],
  },
  {
    id: "x",
    Page: XCallback,
    messageType: "x_oauth_callback",
    connect: svc.connectX,
    success: { code: "auth-code", state: "st" },
    expectedArgs: ["auth-code", "st", ENTRY],
  },
  {
    id: "threads",
    Page: ThreadsCallback,
    messageType: "threads_oauth_callback",
    connect: svc.connectThreads,
    // Threads forwards `state` since 2026-09-28 (server binds it like X's).
    success: { code: "auth-code", state: "st" },
    expectedArgs: ["auth-code", "st", ENTRY],
  },
  {
    id: "linkedin",
    Page: LinkedInCallback,
    messageType: "linkedin_oauth_callback",
    connect: svc.connectLinkedIn,
    success: { code: "auth-code", state: "st" },
    expectedArgs: ["auth-code", "st", ENTRY],
  },
  {
    // Documented divergence: this page has NO `window.opener` branch.
    id: "insights",
    Page: InsightsCallback,
    messageType: null,
    connect: svc.connectThreads,
    success: { code: "auth-code", state: "st" },
    expectedArgs: ["auth-code", "st", ENTRY],
  },
  {
    id: "bluesky",
    Page: BlueskyCallback,
    messageType: "bluesky_oauth_callback",
    connect: svc.connectBluesky,
    success: { code: "auth-code", state: "st", iss: "https://bsky.social" },
    expectedArgs: ["auth-code", "st", "https://bsky.social", ENTRY],
  },
];

const WITH_POPUP = CALLBACKS.filter((c) => c.messageType !== null);

function fakeOpener() {
  const postMessage = vi.fn();
  const opener = { postMessage, closed: false };
  Object.defineProperty(window, "opener", { value: opener, configurable: true, writable: true });
  return { postMessage };
}

beforeEach(() => {
  // The full-page exchange is an authenticated POST: without a session the pages
  // now bounce to /login instead of spending the code. Part of the fixture.
  localStorage.setItem("auth_token", "test-session");
  // `shouldAdvanceTime` keeps `waitFor` usable while still letting us flush the
  // two deliberate timeouts these pages schedule (see afterEach + bluesky).
  vi.useFakeTimers({ shouldAdvanceTime: true });
  svc.consumeOAuthEntryPoint.mockReturnValue(ENTRY);
  for (const spec of CALLBACKS) spec.connect.mockResolvedValue({ id: "conn-1" });
  vi.spyOn(window, "close").mockImplementation(() => {});
});

afterEach(() => {
  // Flush the pages' deliberate timers (Bluesky's deferred close) so none
  // outlives its case and acts on the next one's DOM.
  cleanup();
  vi.advanceTimersByTime(3100);
  vi.useRealTimers();
  Object.defineProperty(window, "opener", { value: null, configurable: true, writable: true });
});

describe("popup handshake: the opener owns the code, the popup never spends it", () => {
  it.each(WITH_POPUP)(
    "$id hands the params to the opener and closes without touching the API",
    async ({ Page, messageType, connect, success }) => {
      const { postMessage } = fakeOpener();
      setSearchParams(success);
      const location = stubLocation("http://localhost:5550/accounts/x/callback");
      Object.assign(location, { protocol: "http:", port: "5550", hostname: "localhost" });

      render(<Page />);
      // bluesky defers close() by 100 ms so the opener can receive the message.
      await vi.advanceTimersByTimeAsync(200);

      expect(postMessage).toHaveBeenCalled();
      expect(postMessage.mock.calls[0][0]).toMatchObject({ type: messageType });
      // THE assertion: a popup that also POSTs burns the single-use code and
      // the opener's own exchange then fails on a successful authorization.
      expect(connect).not.toHaveBeenCalled();
    },
  );

  it.each(WITH_POPUP)("$id never broadcasts the code with a wildcard origin", async ({ Page, success }) => {
    const { postMessage } = fakeOpener();
    setSearchParams(success);
    const location = stubLocation("http://localhost:5550/callback");
    Object.assign(location, { protocol: "http:", port: "5550", hostname: "localhost" });

    render(<Page />);
    await vi.advanceTimersByTimeAsync(200);

    const targets = postMessage.mock.calls.map((call) => call[1] as string);
    expect(targets.length).toBeGreaterThan(0);
    // "*" would hand a live authorization code to any site that opened us.
    expect(targets).not.toContain("*");
    for (const target of targets) {
      expect(target, "every target must be an explicit http(s) origin").toMatch(
        /^https?:\/\/[^/]+$/,
      );
    }
  });

  it("x/threads/linkedin target exactly their own origin", async () => {
    for (const spec of WITH_POPUP.filter((c) => c.id !== "bluesky")) {
      const { postMessage } = fakeOpener();
      setSearchParams(spec.success);

      render(<spec.Page />);
      await vi.advanceTimersByTimeAsync(0);

      expect(postMessage.mock.calls[0][1], `${spec.id} target origin`).toBe(window.location.origin);
      cleanup();
      vi.advanceTimersByTime(3100);
    }
  });

  it("bluesky targets only the local origins its 127.0.0.1 redirect can land on", async () => {
    // AT Protocol forces the loopback IP for local clients while the app runs on
    // localhost — a single-origin postMessage would be silently dropped. The
    // allowlist is the price; it must stay an allowlist.
    const { postMessage } = fakeOpener();
    setSearchParams({ code: "c", state: "s" });
    const location = stubLocation("http://127.0.0.1:5550/accounts/bluesky/callback");
    Object.assign(location, { protocol: "http:", port: "5550", hostname: "127.0.0.1" });

    render(<BlueskyCallback />);
    await vi.advanceTimersByTimeAsync(200);

    const targets = postMessage.mock.calls.map((call) => call[1] as string);
    expect(new Set(targets)).toEqual(
      new Set(["http://127.0.0.1:5550", "http://localhost:5550"]),
    );
    expect(svc.connectBluesky).not.toHaveBeenCalled();
  });

  it("the insights callback has no popup branch — it spends the code itself", async () => {
    // Pinned, not endorsed: every sibling hands the code back to the opener.
    // If this page is ever wired to the popup connect modal, it will double-spend
    // the code and this test is the thing that says so.
    fakeOpener();
    setSearchParams({ code: "auth-code", state: "st" });

    render(<InsightsCallback />);

    await waitFor(() => expect(svc.connectThreads).toHaveBeenCalledTimes(1));
  });
});

describe("provider refusals never reach the API", () => {
  it.each(CALLBACKS)("$id turns ?error= into a toast and a bounce to /accounts", async ({ Page, connect }) => {
    setSearchParams({ error: "access_denied" });

    render(<Page />);

    await waitFor(() => expect(mockRouter.replace).toHaveBeenCalledWith("/settings/channels"));
    expect(connect).not.toHaveBeenCalled();
    expect(toast.error).toHaveBeenCalledTimes(1);
  });

  it.each(CALLBACKS)("$id refuses to call the API with no authorization params", async ({ Page, connect }) => {
    setSearchParams({});

    render(<Page />);

    await waitFor(() => expect(mockRouter.replace).toHaveBeenCalledWith("/settings/channels"));
    expect(connect).not.toHaveBeenCalled();
    expect(toast.error).toHaveBeenCalledTimes(1);
  });
});

describe("the full-page exchange", () => {
  it.each(CALLBACKS)("$id forwards every param plus the entry point, once", async (spec) => {
    setSearchParams(spec.success);

    render(<spec.Page />);

    await waitFor(() => expect(spec.connect).toHaveBeenCalledTimes(1));
    expect(spec.connect).toHaveBeenCalledWith(...spec.expectedArgs);
    // The entry point is read destructively; a second read would return
    // undefined and lose the attribution for this connect.
    expect(svc.consumeOAuthEntryPoint).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(mockRouter.replace).toHaveBeenCalledWith("/settings/channels"));
    expect(toast.success).toHaveBeenCalledTimes(1);
  });

  it.each(CALLBACKS.filter((item) => ["x", "threads", "bluesky", "linkedin", "tiktok", "pinterest", "youtube"].includes(item.id)))(
    "$id returns a popup-blocked welcome connection to the mandatory wizard",
    async (spec) => {
      svc.consumeOAuthEntryPoint.mockReturnValue("welcome");
      setSearchParams(spec.success);

      render(<spec.Page />);

      await waitFor(() => expect(spec.connect).toHaveBeenCalledTimes(1));
      await waitFor(() => expect(mockRouter.replace).toHaveBeenCalledWith("/welcome"));
    },
  );

  it.each(CALLBACKS)("$id spends the code once even when the effect re-runs", async (spec) => {
    setSearchParams(spec.success);

    const { rerender } = render(<spec.Page />);
    await waitFor(() => expect(spec.connect).toHaveBeenCalledTimes(1));
    // Hand the effect a FRESH `searchParams` object so its deps actually change
    // and it re-fires — a stable ref would let the effect never re-run and the
    // guard would pass for the wrong reason. This is what forces the page's own
    // processedRef / module-level `_processed` guard to be the thing under test.
    setSearchParams({ ...spec.success });
    rerender(<spec.Page />);
    await vi.advanceTimersByTimeAsync(0);

    // A second POST re-uses a consumed code: the provider rejects it and the
    // user is told the connect failed on a connect that already worked.
    expect(spec.connect).toHaveBeenCalledTimes(1);
  });

  it.each(CALLBACKS)("$id keeps the user moving when the exchange fails", async (spec) => {
    spec.connect.mockRejectedValue(new ApiError(500, "boom"));
    vi.spyOn(console, "error").mockImplementation(() => {});
    setSearchParams(spec.success);

    render(<spec.Page />);

    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
    // Never leave them parked on a spinner: /accounts is where the retry lives.
    await waitFor(() => expect(mockRouter.replace).toHaveBeenCalledWith("/settings/channels"));
    expect(toast.success).not.toHaveBeenCalled();
  });
});

describe("a logged-out landing never spends the code", () => {
  // Prod 2026-09-17: an iOS Safari visitor arrived at /accounts/threads/callback
  // straight from threads.com with no session. The page POSTed anyway, the
  // backend answered 401 "Not authenticated" (FastAPI's wording for a request
  // that carried no Authorization header at all), the single-use code was burnt,
  // and the user got "Failed to connect Threads" on the login screen plus a
  // reported crash. The public callbacks must ask for the sign-in instead.
  const PUBLIC = CALLBACKS.filter((c) => ["x", "threads", "bluesky", "linkedin", "tiktok", "pinterest", "youtube"].includes(c.id));

  it.each(PUBLIC)("$id sends the user to /login without calling the API", async (spec) => {
    localStorage.removeItem("auth_token");
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    setSearchParams(spec.success);

    render(<spec.Page />);

    await waitFor(() => expect(mockRouter.replace).toHaveBeenCalledWith("/login"));
    expect(spec.connect).not.toHaveBeenCalled();
    expect(toast.error).toHaveBeenCalledTimes(1);
    // A missing login is not a crash — nothing here may reach Analytics.
    expect(consoleError).not.toHaveBeenCalled();
  });
});

describe("error reporting hygiene on the X callback", () => {
  it("shows the provider's own reason for a 4xx and does not report it as a crash", async () => {
    // A suspended X account is an explained refusal, not a bug. Logging it would
    // put a user-caused outcome into product analytics Error Tracking as a production
    // incident, and the user would see a useless "Failed to connect X".
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    svc.connectX.mockRejectedValue(new ApiError(400, "Your X account is suspended"));
    setSearchParams({ code: "c", state: "s" });

    render(<XCallback />);

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Your X account is suspended"));
    expect(consoleError).not.toHaveBeenCalled();
  });

  it("applies the same rule on the Threads callback", async () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    svc.connectThreads.mockRejectedValue(new ApiError(400, "Authorization expired"));
    setSearchParams({ code: "c", state: "s" });

    render(<ThreadsCallback />);

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Authorization expired"));
    expect(consoleError).not.toHaveBeenCalled();
  });

  it("reports a 5xx as a crash, because that one IS ours", async () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    svc.connectX.mockRejectedValue(new ApiError(502, "Bad gateway"));
    setSearchParams({ code: "c", state: "s" });

    render(<XCallback />);

    await waitFor(() => expect(consoleError).toHaveBeenCalledTimes(1));
    expect(toast.error).toHaveBeenCalledWith("Failed to connect X");
  });
});

describe("bluesky is deliberately outside the (protected) tree", () => {
  it("completes a connect with no auth layout mounted at all", async () => {
    // The AT Protocol redirect lands on 127.0.0.1, a different browser origin
    // from localhost, so the auth token is invisible and (protected) would
    // bounce the user to /login mid-OAuth. This page must stand alone.
    setSearchParams({ code: "c", state: "s", iss: "https://bsky.social" });

    render(<BlueskyCallback />);

    await waitFor(() => expect(svc.connectBluesky).toHaveBeenCalledTimes(1));
    expect(mockRouter.replace).toHaveBeenCalledWith("/settings/channels");
  });
});
