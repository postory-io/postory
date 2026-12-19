/**
 * The OAuth callback pages are one-shot: the authorization `code` they
 * receive is single-use. A double-run double-connects (or burns the code and
 * strands the user), and a `postMessage` sent to `"*"` would leak an account
 * grant to whatever page happens to own the opener.
 *
 * The connector service is mocked because the subject here is the handoff, not
 * the HTTP call — and "zero API calls happened" is the assertion in the popup
 * branch, which a network-level fake cannot state as clearly.
 */
import type { ReactElement } from "react";
import { render as renderBare, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mockRouter, setSearchParams } from "@/test/setup";
import { stubLocation } from "@/test/fakes/browser";
import {
  OAUTH_CONNECT_CHANNEL,
  clearOAuthPopupMarker,
  markOAuthPopupOpen,
  readOAuthPopupNonce,
} from "@/lib/oauthConnectChannel";

const svc = vi.hoisted(() => ({
  connectX: vi.fn(),
  connectThreads: vi.fn(),
  connectLinkedIn: vi.fn(),
  connectBluesky: vi.fn(),
  consumeOAuthEntryPoint: vi.fn(),
  consumeOAuthReturnPath: vi.fn(),
}));
vi.mock("@/services/connectors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/connectors")>()),
  ...svc,
}));

// Every capture on these full-page landings goes through captureWhenReady:
// a mount-time raw capture runs before the deferred product analytics init and is dropped.
const ready = vi.hoisted(() => ({ capture: vi.fn() }));
vi.mock("@/lib/analyticsReady", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/analyticsReady")>();
  return { ...actual, captureWhenReady: ready.capture };
});

const toast = vi.hoisted(() => {
  const t = Object.assign(vi.fn(), {
    success: vi.fn(),
    error: vi.fn(),
    warning: vi.fn(),
    info: vi.fn(),
    message: vi.fn(),
    loading: vi.fn(),
    dismiss: vi.fn(),
    custom: vi.fn(),
    promise: vi.fn(),
  });
  return t;
});
vi.mock("sonner", () => ({ toast, Toaster: () => null }));

import { ApiError } from "@/services/api";

import XCallback from "./[lang]/accounts/x/callback/page";
import ThreadsCallback from "./[lang]/accounts/threads/callback/page";
import InsightsCallbackPage from "./[lang]/(protected)/accounts/insights/callback/page";
import BlueskyCallback from "./[lang]/accounts/bluesky/callback/page";
import LinkedInCallbackPage from "./[lang]/accounts/linkedin/callback/page";
import { IntlWrapper } from "@/test/render";

// The pages speak through react-intl, so they render under the real provider with en.json.
const render = (ui: ReactElement) => renderBare(ui, { wrapper: IntlWrapper });

const ALL_SERVICES = [
  svc.connectX,
  svc.connectThreads,
  svc.connectLinkedIn,
  svc.connectBluesky,
];

// jsdom's real `window.close()` tears the document down, and the Bluesky page
// calls it from a 100 ms timer that can outlive the test. Replaced once, for the
// whole file, so a late timer can never destroy the next test's DOM.
const closeSpy = vi.fn();
window.close = closeSpy;

beforeEach(() => {
  // Every full-page exchange below is an authenticated POST. The pages now
  // refuse to spend the code without a session (a logged-out landing used to
  // 401), so the session is part of the fixture, not an implementation detail.
  localStorage.setItem("auth_token", "test-session");
  for (const fn of ALL_SERVICES) fn.mockResolvedValue({ id: "conn-1" });
  svc.consumeOAuthEntryPoint.mockReturnValue("connect_modal");
  // Same reason: Bluesky's deferred fallback calls location.replace(). The
  // shared stub omits protocol/port/hostname, which Bluesky's origin list reads.
  Object.assign(stubLocation("http://localhost:3000/accounts/callback"), {
    protocol: "http:",
    port: "3000",
    hostname: "localhost",
  });
});

/** A minimal `window.opener` — presence of one is what selects the popup branch. */
function stubOpener() {
  const postMessage = vi.fn();
  Object.defineProperty(window, "opener", {
    value: { postMessage, closed: false },
    configurable: true,
    writable: true,
  });
  return {
    postMessage,
    restore() {
      Object.defineProperty(window, "opener", { value: null, configurable: true, writable: true });
    },
  };
}

const POPUP_CALLBACKS = [
  ["x", XCallback, "x_oauth_callback"],
  ["threads", ThreadsCallback, "threads_oauth_callback"],
  ["bluesky", BlueskyCallback, "bluesky_oauth_callback"],
  ["linkedin", LinkedInCallbackPage, "linkedin_oauth_callback"],
] as const;

describe.each(POPUP_CALLBACKS)("%s callback — popup handoff", (_name, Page, type) => {
  it("hands the params to the opener, closes, and calls no connector API itself", async () => {
    const opener = stubOpener();
    setSearchParams({ code: "abc", state: "st" });

    try {
      render(<Page />);

      await waitFor(() => expect(opener.postMessage).toHaveBeenCalled());
      expect(opener.postMessage.mock.calls[0][0]).toMatchObject({ type, code: "abc" });
      for (const fn of ALL_SERVICES) expect(fn).not.toHaveBeenCalled();
      await waitFor(() => expect(closeSpy).toHaveBeenCalled());
    } finally {
      opener.restore();
    }
  });

  it("never broadcasts the grant with a wildcard target origin", async () => {
    const opener = stubOpener();
    setSearchParams({ code: "abc", state: "st" });

    try {
      render(<Page />);

      await waitFor(() => expect(opener.postMessage).toHaveBeenCalled());
      const origins = opener.postMessage.mock.calls.map((call) => call[1]);
      expect(origins).not.toContain("*");
      expect(origins).toContain(window.location.origin);
      // Let the deferred close/navigate run while the location stub is installed.
      await waitFor(() => expect(closeSpy).toHaveBeenCalled());
    } finally {
      opener.restore();
    }
  });
});

const FULL_PAGE_CALLBACKS = [
  ["x", XCallback, svc.connectX],
  ["threads", ThreadsCallback, svc.connectThreads],
  ["insights", InsightsCallbackPage, svc.connectThreads],
  ["bluesky", BlueskyCallback, svc.connectBluesky],
  ["linkedin", LinkedInCallbackPage, svc.connectLinkedIn],
] as const;

describe.each(FULL_PAGE_CALLBACKS)("%s callback — full-page flow", (_name, Page, connect) => {
  it("shows the denial and returns to /accounts without spending the code", async () => {
    setSearchParams({ error: "access_denied" });

    render(<Page />);

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Authorization was denied"));
    expect(mockRouter.replace).toHaveBeenCalledWith("/settings/channels");
    expect(connect).not.toHaveBeenCalled();
  });

  it("refuses a callback that arrived without a code", async () => {
    setSearchParams({ state: "st" });

    render(<Page />);

    await waitFor(() => expect(toast.error).toHaveBeenCalled());
    expect(mockRouter.replace).toHaveBeenCalledWith("/settings/channels");
    expect(connect).not.toHaveBeenCalled();
  });

  it("connects exactly once even when the effect is invoked twice", async () => {
    setSearchParams({ code: "abc", state: "st" });

    const { rerender } = render(<Page />);
    await waitFor(() => expect(connect).toHaveBeenCalledTimes(1));
    rerender(<Page />);

    expect(connect).toHaveBeenCalledTimes(1);
  });

  it("confirms success and returns to /accounts", async () => {
    setSearchParams({ code: "abc", state: "st" });

    render(<Page />);

    await waitFor(() => expect(toast.success).toHaveBeenCalled());
    expect(mockRouter.replace).toHaveBeenCalledWith("/settings/channels");
  });
});

describe("x callback — the connect call", () => {
  it("forwards code, state and the stored entry point verbatim", async () => {
    setSearchParams({ code: "abc", state: "st" });

    render(<XCallback />);

    await waitFor(() =>
      expect(svc.connectX).toHaveBeenCalledExactlyOnceWith("abc", "st", "connect_modal"),
    );
  });

  it("shows X's own reason for a 4xx refusal and does not report it as a crash", async () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    svc.connectX.mockRejectedValue(new ApiError(400, "Account suspended"));
    setSearchParams({ code: "abc", state: "st" });

    render(<XCallback />);

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Account suspended"));
    expect(consoleError).not.toHaveBeenCalled();
    expect(await screen.findByText(/Connection failed/)).toBeInTheDocument();
  });

  it("falls back to a generic message and reports a 5xx, which is a real crash", async () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    svc.connectX.mockRejectedValue(new ApiError(500, "boom"));
    setSearchParams({ code: "abc", state: "st" });

    render(<XCallback />);

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Failed to connect X"));
    expect(consoleError).toHaveBeenCalledTimes(1);
  });
});

describe("threads callback — the connect call", () => {
  it("forwards code, state and the stored entry point, so the server binds the callback", async () => {
    setSearchParams({ code: "abc", state: "st" });

    render(<ThreadsCallback />);

    await waitFor(() =>
      expect(svc.connectThreads).toHaveBeenCalledExactlyOnceWith("abc", "st", "connect_modal"),
    );
  });

  it("hands the state to the opener with the code", async () => {
    const opener = stubOpener();
    setSearchParams({ code: "abc", state: "st" });

    try {
      render(<ThreadsCallback />);

      await waitFor(() => expect(opener.postMessage).toHaveBeenCalled());
      expect(opener.postMessage.mock.calls[0][0]).toMatchObject({ code: "abc", state: "st" });
      await waitFor(() => expect(closeSpy).toHaveBeenCalled());
    } finally {
      opener.restore();
    }
  });

  it("keeps the generic message for a structured plan-limit error, which has its own dialog", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    svc.connectThreads.mockRejectedValue(
      new ApiError(429, { code: "connectors_limit", message: "Upgrade" }),
    );
    setSearchParams({ code: "abc", state: "st" });

    render(<ThreadsCallback />);

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Failed to connect Threads"));
  });
});

// Meta always echoes `state`, so a callback without one is a crafted
// `?code=ATTACKER` link: posting it would spend the victim's pending server
// marker through the backend's state-less fallback. Both pages refuse it unsent.
describe.each([
  ["threads", ThreadsCallback],
  ["insights", InsightsCallbackPage],
] as const)("%s callback — a callback without state", (_name, Page) => {
  it("is refused before any request, with the failure UI and a missing_state event", async () => {
    setSearchParams({ code: "ATTACKER" });

    render(<Page />);

    expect(await screen.findByText("Connection failed. Redirecting...")).toBeInTheDocument();
    expect(toast.error).toHaveBeenCalled();
    expect(mockRouter.replace).toHaveBeenCalledWith("/settings/channels");
    expect(ready.capture).toHaveBeenCalledWith("oauth_connect_failed", {
      platform: "threads",
      entry_point: "connect_modal",
      reason: "missing_state",
    });
    expect(svc.connectThreads).not.toHaveBeenCalled();
  });
});

// The same crafted link, refused BEFORE either relay: this page is always the
// current bundle, while a drawer waiting in a tab loaded before 2026-09-28 would
// post the bare code and spend the server's per-user marker.
describe("threads callback — a code without state never reaches a waiting drawer", () => {
  it("is not handed to an opener", async () => {
    const opener = stubOpener();
    setSearchParams({ code: "ATTACKER" });

    try {
      render(<ThreadsCallback />);

      expect(await screen.findByText("Connection failed. Redirecting...")).toBeInTheDocument();
      expect(opener.postMessage).not.toHaveBeenCalled();
      expect(closeSpy).not.toHaveBeenCalled();
      expect(svc.connectThreads).not.toHaveBeenCalled();
    } finally {
      opener.restore();
    }
  });

  it("is not announced on the channel, and leaves the genuine attempt's marker", async () => {
    const nonce = markOAuthPopupOpen("threads_oauth_callback");
    const drawerSide = new BroadcastChannel(OAUTH_CONNECT_CHANNEL);
    const heard: unknown[] = [];
    drawerSide.addEventListener("message", (event) => heard.push(event.data));
    setSearchParams({ code: "ATTACKER" });

    try {
      render(<ThreadsCallback />);

      expect(await screen.findByText("Connection failed. Redirecting...")).toBeInTheDocument();
      await new Promise((resolve) => setTimeout(resolve, 50));
      expect(heard).toEqual([]);
      expect(readOAuthPopupNonce("threads_oauth_callback")).toBe(nonce);
    } finally {
      drawerSide.close();
      clearOAuthPopupMarker("threads_oauth_callback");
    }
  });
});

// A same-tab launch (Chrome on Android) navigated away from the page it began
// on; the callback returns there, success or failure — not to /accounts.
describe.each([
  ["x", XCallback, svc.connectX],
  ["threads", ThreadsCallback, svc.connectThreads],
  ["insights", InsightsCallbackPage, svc.connectThreads],
  ["linkedin", LinkedInCallbackPage, svc.connectLinkedIn],
] as const)("%s callback — the page a same-tab launch left", (_name, Page, connect) => {
  it("is where a success returns", async () => {
    svc.consumeOAuthReturnPath.mockReturnValue("/calendar?view=week");
    setSearchParams({ code: "abc", state: "st" });

    render(<Page />);

    await waitFor(() => expect(mockRouter.replace).toHaveBeenCalledWith("/calendar?view=week"));
    expect(svc.consumeOAuthReturnPath).toHaveBeenCalledTimes(1);
  });

  it("is where a failure returns", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    connect.mockRejectedValue(new ApiError(400, "Invalid or expired authorization"));
    svc.consumeOAuthReturnPath.mockReturnValue("/app");
    setSearchParams({ code: "abc", state: "st" });

    render(<Page />);

    await waitFor(() => expect(mockRouter.replace).toHaveBeenCalledWith("/app"));
  });
});

describe("x callback — a same-tab X reauth", () => {
  it("says to retry the action, since XReauthProvider never hears it", async () => {
    svc.consumeOAuthEntryPoint.mockReturnValue("x_reauth");
    setSearchParams({ code: "abc", state: "st" });

    render(<XCallback />);

    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith("X reconnected — you can retry your action now."),
    );
  });
});

const TELEMETRY_CALLBACKS = [
  ["x", XCallback, svc.connectX],
  ["threads", ThreadsCallback, svc.connectThreads],
  ["linkedin", LinkedInCallbackPage, svc.connectLinkedIn],
] as const;

// Both of these used to fail without a trace: the no-session branch makes no
// request (the backend never sees it), and the catch sent nothing to Analytics.
describe.each(TELEMETRY_CALLBACKS)("%s callback — failure telemetry", (platform, Page, connect) => {
  it("reports an exchange failure with its HTTP status", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    connect.mockRejectedValue(new ApiError(400, "Invalid or expired authorization"));
    setSearchParams({ code: "abc", state: "st" });

    render(<Page />);

    await waitFor(() =>
      expect(ready.capture).toHaveBeenCalledWith("oauth_connect_failed", {
        platform,
        entry_point: "connect_modal",
        reason: "exchange_error",
        status: 400,
      }),
    );
  });

  it("reports a callback with no session, and does not spend the code", async () => {
    localStorage.removeItem("auth_token");
    setSearchParams({ code: "abc", state: "st" });

    render(<Page />);

    await waitFor(() => expect(mockRouter.replace).toHaveBeenCalledWith("/login"));
    expect(ready.capture).toHaveBeenCalledWith("oauth_connect_failed", {
      platform,
      entry_point: "connect_modal",
      reason: "no_session",
    });
    expect(connect).not.toHaveBeenCalled();
  });
});

describe("bluesky callback", () => {
  it("renders and connects with no auth layout mounted — it sits outside (protected) on purpose", async () => {
    setSearchParams({ code: "abc", state: "st", iss: "https://bsky.social" });

    render(<BlueskyCallback />);

    await waitFor(() =>
      expect(svc.connectBluesky).toHaveBeenCalledExactlyOnceWith(
        "abc",
        "st",
        "https://bsky.social",
        "connect_modal",
      ),
    );
  });

  it("notifies both local origins, because the opener may be on localhost while we are on 127.0.0.1", async () => {
    const opener = stubOpener();
    setSearchParams({ code: "abc", state: "st" });

    try {
      render(<BlueskyCallback />);

      await waitFor(() => expect(opener.postMessage).toHaveBeenCalled());
      const origins = opener.postMessage.mock.calls.map((call) => call[1]);
      expect(new Set(origins)).toEqual(
        new Set(["http://localhost:3000", "http://127.0.0.1:3000"]),
      );
      await waitFor(() => expect(closeSpy).toHaveBeenCalled());
    } finally {
      opener.restore();
    }
  });
});

describe("insights callback", () => {
  // BUG (live): every other callback checks `window.opener` first and hands the
  // code back to the opener. This one does not, so when the Insights connect is
  // opened as a popup the code is spent inside the popup and the parent window
  // never learns the account connected. Pinned as-is; flip to the popup-handoff
  // expectation when the branch is added.
  it("currently spends the code itself even when opened as a popup", async () => {
    const opener = stubOpener();
    setSearchParams({ code: "abc", state: "st" });

    try {
      render(<InsightsCallbackPage />);

      await waitFor(() => expect(svc.connectThreads).toHaveBeenCalledTimes(1));
      expect(opener.postMessage).not.toHaveBeenCalled();
    } finally {
      opener.restore();
    }
  });
});

describe("linkedin callback", () => {
  it("sits outside (protected) and connects with code, state and the entry point", async () => {
    setSearchParams({ code: "abc", state: "st" });

    render(<LinkedInCallbackPage />);

    await waitFor(() =>
      expect(svc.connectLinkedIn).toHaveBeenCalledExactlyOnceWith("abc", "st", "connect_modal"),
    );
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("LinkedIn Personal connected"));
  });

  // LinkedIn always echoes `state`: a bare `?code=` is a crafted link, refused
  // before the opener relay so it never reaches a waiting drawer.
  it("refuses a code without state before any relay or request", async () => {
    const opener = stubOpener();
    setSearchParams({ code: "ATTACKER" });

    try {
      render(<LinkedInCallbackPage />);

      expect(await screen.findByText("Connection failed. Redirecting...")).toBeInTheDocument();
      expect(opener.postMessage).not.toHaveBeenCalled();
      expect(ready.capture).toHaveBeenCalledWith("oauth_connect_failed", {
        platform: "linkedin",
        entry_point: "connect_modal",
        reason: "missing_state",
      });
      expect(svc.connectLinkedIn).not.toHaveBeenCalled();
    } finally {
      opener.restore();
    }
  });
});
