/**
 * `/auth/google/callback` lands the Google redirect (iOS fallback, Android
 * first). On Android, Back from a signed-in page walks through
 * accounts.google.com and re-lands here with the stash already consumed — a
 * signed-in user goes back to /app silently; a signed-out one still sees the
 * error. Every capture fires at mount, before analytics.init, so it must go
 * through `captureWhenReady` (a raw capture there is dropped).
 */
import { screen, waitFor } from "@testing-library/react";
import analytics from "@/lib/analytics";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { stubLocation } from "@/test/fakes/browser";
import { renderWithProviders } from "@/test/render";
import type { AuthContextType } from "@/contexts/AuthContext";

const ready = vi.hoisted(() => ({ capture: vi.fn() }));
vi.mock("@/lib/analyticsReady", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/analyticsReady")>();
  return { ...actual, captureWhenReady: ready.capture };
});

const session = vi.hoisted(() => ({
  user: null as unknown,
  isAuthenticated: false,
  isLoading: false,
  loginWithGoogle: vi.fn(),
}));
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => session }));

import GoogleCallbackPage from "./page";

const STASH_KEY = "postory_google_redirect";

function stash(state: string, next: string | null = null, source: string | null = null) {
  sessionStorage.setItem(STASH_KEY, JSON.stringify({ state, next, source, createdAt: Date.now() }));
}

function land(hash: string) {
  return stubLocation(`https://postory.io/auth/google/callback${hash}`);
}

function status() {
  return screen.getByTestId("google-login-status");
}

beforeEach(() => {
  ready.capture.mockReset();
  vi.mocked(analytics.capture).mockReset();
  session.user = null;
  session.isAuthenticated = false;
  session.isLoading = false;
  session.loginWithGoogle = vi.fn<AuthContextType["loginWithGoogle"]>();
});
afterEach(() => vi.restoreAllMocks());

describe("GoogleCallbackPage — return with no matching stash", () => {
  it("signed in: replaces to /app, no error card, captures redirect_revisit_signed_in", async () => {
    session.isAuthenticated = true;
    const location = land("#access_token=x&state=y");

    renderWithProviders(<GoogleCallbackPage />);

    await waitFor(() => expect(location.replace).toHaveBeenCalledExactlyOnceWith("/app"));
    expect(status()).toHaveAttribute("data-state", "loading");
    expect(ready.capture).toHaveBeenCalledExactlyOnceWith("google_login_failed", {
      status: null,
      detail: "redirect_revisit_signed_in",
      cause: "redirect_invalid_state",
    });
    expect(analytics.capture).not.toHaveBeenCalled();
    expect(session.loginWithGoogle).not.toHaveBeenCalled();
  });

  it("signed in + error fragment with no stash: also back to /app", async () => {
    session.isAuthenticated = true;
    const location = land("#error=access_denied&state=y");

    renderWithProviders(<GoogleCallbackPage />);

    await waitFor(() => expect(location.replace).toHaveBeenCalledExactlyOnceWith("/app"));
    expect(ready.capture).toHaveBeenCalledExactlyOnceWith("google_login_failed", {
      status: null,
      detail: "redirect_revisit_signed_in",
      cause: "redirect_access_denied",
    });
  });

  it("waits for auth to load: no error flash, then /app once signed in", async () => {
    session.isLoading = true;
    const location = land("#access_token=x&state=y");

    const { rerender } = renderWithProviders(<GoogleCallbackPage />);

    expect(status()).toHaveAttribute("data-state", "loading");
    expect(ready.capture).not.toHaveBeenCalled();
    expect(location.replace).not.toHaveBeenCalled();

    session.isLoading = false;
    session.isAuthenticated = true;
    rerender(<GoogleCallbackPage />);

    await waitFor(() => expect(location.replace).toHaveBeenCalledExactlyOnceWith("/app"));
    expect(screen.queryByText("We couldn't finish signing you in")).not.toBeInTheDocument();
  });

  it("signed out: today's error card, redirect_invalid_state, no navigation", async () => {
    const location = land("#access_token=x&state=y");

    renderWithProviders(<GoogleCallbackPage />);

    expect(await screen.findByText("We couldn't finish signing you in")).toBeInTheDocument();
    expect(
      screen.getByText("Google sign-in could not be completed. Please try again."),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to sign in" })).toHaveAttribute("href", "/login");
    expect(ready.capture).toHaveBeenCalledExactlyOnceWith("google_login_failed", {
      status: null,
      detail: "redirect_invalid_state",
    });
    expect(analytics.capture).not.toHaveBeenCalled();
    expect(location.replace).not.toHaveBeenCalled();
  });
});

describe("GoogleCallbackPage — a return this tab started", () => {
  it("happy path: exchanges the token and goes to the stashed next", async () => {
    stash("s1", "/following", "hook-generator");
    vi.mocked(session.loginWithGoogle).mockResolvedValue({
      access_token: "t",
      token_type: "bearer",
      requires_welcome: false,
    });
    const location = land("#access_token=tok&state=s1");
    const replaceState = vi.spyOn(window.history, "replaceState");

    renderWithProviders(<GoogleCallbackPage />);

    await waitFor(() => expect(location.replace).toHaveBeenCalledExactlyOnceWith("/following"));
    expect(session.loginWithGoogle).toHaveBeenCalledWith(
      // `source`: the sign-up page's ?ref, or the account is credited to no page.
      expect.objectContaining({ token: "tok", next: "/following", source: "hook-generator" }),
    );
    expect(ready.capture).not.toHaveBeenCalled();
    // The token never lingers in the address bar.
    expect(replaceState).toHaveBeenCalledWith(null, "", "/auth/google/callback");
  });

  it("cancelled at Google with a stash: error stays, even when signed in", async () => {
    session.isAuthenticated = true;
    stash("s1");
    const location = land("#error=access_denied&state=s1");

    renderWithProviders(<GoogleCallbackPage />);

    expect(await screen.findByText("Google sign-in was cancelled.")).toBeInTheDocument();
    expect(ready.capture).toHaveBeenCalledExactlyOnceWith("google_login_failed", {
      status: null,
      detail: "redirect_access_denied",
    });
    expect(location.replace).not.toHaveBeenCalled();
  });

  it("exchange failure is captured through captureWhenReady", async () => {
    stash("s1");
    vi.mocked(session.loginWithGoogle).mockRejectedValue(new Error("boom"));
    land("#access_token=tok&state=s1");

    renderWithProviders(<GoogleCallbackPage />);

    expect(await screen.findByText("Failed to authenticate with Google")).toBeInTheDocument();
    expect(ready.capture).toHaveBeenCalledExactlyOnceWith("google_login_failed", {
      status: null,
      detail: "Error: boom",
    });
    expect(analytics.capture).not.toHaveBeenCalled();
  });
});
