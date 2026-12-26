/**
 * What only some OAuth callback pages do: refuse a code with no `state`, return to
 * the page a same-tab launch left, word a refusal. What every page owes its
 * single-use code is the matrix in oauthCallbacks.integration.test.tsx.
 *
 * The connector service is mocked because the subject here is the handoff, not
 * the HTTP call — and "zero API calls happened" is the assertion in the popup
 * branch, which a network-level fake cannot state as clearly.
 */
import type { ReactElement } from "react";
import { render as renderBare, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mockRouter, setSearchParams } from "@/test/setup";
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
  connectTikTok: vi.fn(),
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
import LinkedInCallbackPage from "./[lang]/accounts/linkedin/callback/page";
import TikTokCallback from "./[lang]/accounts/tiktok/callback/page";
import { IntlWrapper } from "@/test/render";

// The pages speak through react-intl, so they render under the real provider with en.json.
const render = (ui: ReactElement) => renderBare(ui, { wrapper: IntlWrapper });

const ALL_SERVICES = [
  svc.connectX,
  svc.connectThreads,
  svc.connectLinkedIn,
  svc.connectTikTok,
];

// jsdom's real `window.close()` tears the document down.
const closeSpy = vi.fn();
window.close = closeSpy;

beforeEach(() => {
  // Every full-page exchange below is an authenticated POST. The pages now
  // refuse to spend the code without a session (a logged-out landing used to
  // 401), so the session is part of the fixture, not an implementation detail.
  localStorage.setItem("auth_token", "test-session");
  for (const fn of ALL_SERVICES) fn.mockResolvedValue({ id: "conn-1" });
  svc.consumeOAuthEntryPoint.mockReturnValue("connect_modal");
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

describe("threads callback — a refusal", () => {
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
  // The landing five networks share.
  ["tiktok", TikTokCallback, svc.connectTikTok],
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

describe("linkedin callback", () => {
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
