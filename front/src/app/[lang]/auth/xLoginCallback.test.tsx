/**
 * `/auth/x/callback` is the page that *creates* the session, so the branches
 * that matter are the ones that decide where an authenticated user lands and
 * what happens when X gives us no email address.
 *
 * The service layer is mocked: the subject is the routing decision, not the
 * HTTP call, and "we never navigated" is only stateable that way.
 */
import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import analytics from "@/lib/analytics";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mockRouter, setSearchParams } from "@/test/setup";
import { stubLocation } from "@/test/fakes/browser";
import { renderWithProviders } from "@/test/render";

const svc = vi.hoisted(() => ({
  completeXLogin: vi.fn(),
  completeXSignup: vi.fn(),
  getXLoginAuthUrl: vi.fn(),
  markXWelcomeDone: vi.fn(),
}));
vi.mock("@/services/xAuth", () => svc);

// Captures go through captureWhenReady: this page lands on a full page load,
// before the deferred product analytics init, where a raw capture is dropped.
const ready = vi.hoisted(() => ({ capture: vi.fn() }));
vi.mock("@/lib/analyticsReady", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/analyticsReady")>();
  return { ...actual, captureWhenReady: ready.capture };
});

// getMe is how the callback learns who it just signed in, so the cap can be
// decided BEFORE the app loads the new session.
// getRegistrationStatus / register: the suspended screen renders RegisterForm.
const authSvc = vi.hoisted(() => ({
  getMe: vi.fn(),
  getRegistrationStatus: vi.fn(),
  register: vi.fn(),
}));
vi.mock("@/services/auth", () => authSvc);

// RegisterForm's add-account hook reads the session; this page never has one.
const session = vi.hoisted(() => ({
  user: null,
  isAuthenticated: false,
  isLoading: false,
  userStatus: null,
  storedAccounts: [],
  refreshUser: vi.fn(),
  loginWithGoogle: vi.fn(),
}));
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => session }));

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

import { ApiError, getAuthToken, setAuthToken } from "@/services/api";
import { markXLoginCodeSpent } from "@/lib/xLoginSpentCode";
import { listStoredAccounts, MAX_ACCOUNTS } from "@/services/storedAccounts";
import {
  consumeAddAccountSnapshot,
  consumeXSignInContext,
  stashAddAccountSnapshot,
  stashXSignInContext,
} from "@/lib/addAccountRedirect";
import { makeStoredAccount, makeUser, seedStoredAccounts } from "@/test/factories/user";
import { markSameTabLaunch } from "@/services/connectors";
import XCallbackPage from "./x/callback/page";

let location: ReturnType<typeof stubLocation>;

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  location = stubLocation("http://localhost:3000/auth/x/callback");
  setSearchParams({ code: "auth-code", state: "state-token" });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  window.localStorage.clear();
  window.sessionStorage.clear();
});

describe("X login callback", () => {
  it("sends a brand-new user to the post-signup wizard", async () => {
    svc.completeXLogin.mockResolvedValue({
      status: "authenticated",
      access_token: "jwt",
      is_new_user: true,
    });

    renderWithProviders(<XCallbackPage />);

    await waitFor(() => expect(location.replace).toHaveBeenCalledWith("/welcome"));
  });

  it("sends a returning user to the funnel destination it started from", async () => {
    svc.completeXLogin.mockResolvedValue({
      status: "authenticated",
      access_token: "jwt",
      is_new_user: false,
      next: "/media",
    });

    renderWithProviders(<XCallbackPage />);

    await waitFor(() =>
      expect(location.replace).toHaveBeenCalledWith("/media"),
    );
  });

  it("drops an unsafe destination returned by the API", async () => {
    svc.completeXLogin.mockResolvedValue({
      status: "authenticated",
      access_token: "jwt",
      is_new_user: false,
      next: "javascript:alert(1)",
    });

    renderWithProviders(<XCallbackPage />);

    await waitFor(() => expect(location.replace).toHaveBeenCalledWith("/app"));
  });

  it("exchanges the code exactly once", async () => {
    svc.completeXLogin.mockResolvedValue({
      status: "authenticated",
      access_token: "jwt",
      is_new_user: false,
    });

    const { rerender } = renderWithProviders(<XCallbackPage />);
    rerender(<XCallbackPage />);

    await waitFor(() => expect(location.replace).toHaveBeenCalled());
    // The authorization code is single-use — a second exchange burns it and
    // strands the user on an error screen they did nothing to cause.
    expect(svc.completeXLogin).toHaveBeenCalledTimes(1);
  });

  it("asks for an email instead of navigating when X had none", async () => {
    svc.completeXLogin.mockResolvedValue({
      status: "email_required",
      ticket: "ticket-1",
      x_username: "janet",
      x_display_name: "Janet P",
    });

    renderWithProviders(<XCallbackPage />);

    expect(await screen.findByText("@janet")).toBeInTheDocument();
    expect(screen.getByTestId("x-login-status")).toHaveAttribute(
      "data-state",
      "email_required",
    );
    expect(location.replace).not.toHaveBeenCalled();
  });

  it("creates the account once the email is supplied", async () => {
    svc.completeXLogin.mockResolvedValue({
      status: "email_required",
      ticket: "ticket-1",
      x_username: "janet",
    });
    svc.completeXSignup.mockResolvedValue({
      status: "authenticated",
      access_token: "jwt",
      is_new_user: true,
      requires_email_verification: true,
    });

    renderWithProviders(<XCallbackPage />);
    await screen.findByLabelText("Email");

    await userEvent.type(screen.getByLabelText("Email"), "me@example.com");
    await userEvent.click(
      screen.getByRole("button", { name: /create my account/i }),
    );

    await waitFor(() =>
      expect(svc.completeXSignup).toHaveBeenCalledWith(
        "ticket-1",
        "me@example.com",
      ),
    );
    expect(location.replace).toHaveBeenCalledWith("/app");
  });

  it("offers a sign-in link when the address already has an account", async () => {
    svc.completeXLogin.mockResolvedValue({
      status: "email_required",
      ticket: "ticket-1",
      x_username: "janet",
    });
    svc.completeXSignup.mockRejectedValue(
      new ApiError(409, "That email is already registered."),
    );

    renderWithProviders(<XCallbackPage />);
    await screen.findByLabelText("Email");
    await userEvent.type(screen.getByLabelText("Email"), "taken@example.com");
    await userEvent.click(
      screen.getByRole("button", { name: /create my account/i }),
    );

    const error = await screen.findByTestId("x-login-email-error");
    expect(error).toHaveTextContent("That email is already registered.");
    expect(
      screen.getByRole("link", { name: /sign in instead/i }),
    ).toBeInTheDocument();
    expect(location.replace).not.toHaveBeenCalled();
  });

  it("shows the platform's own refusal rather than a generic failure", async () => {
    svc.completeXLogin.mockRejectedValue(
      new ApiError(400, "This X account is suspended."),
    );

    renderWithProviders(<XCallbackPage />);

    expect(await screen.findByText("This X account is suspended.")).toBeInTheDocument();
    expect(location.replace).not.toHaveBeenCalled();
  });

  it("refuses an over-cap add-account and puts the old session back", async () => {
    // Started from /login?addAccount=1 with the browser already full.
    const existing = Array.from({ length: MAX_ACCOUNTS }, (_, i) =>
      makeStoredAccount({ userId: `user-${i}` }),
    );
    seedStoredAccounts(existing, "user-0");
    stashAddAccountSnapshot();
    svc.completeXLogin.mockResolvedValue({
      status: "authenticated",
      access_token: "jwt-c",
      is_new_user: false,
    });
    authSvc.getMe.mockResolvedValue(
      makeUser({ id: "user-c", email: "c@test.postory", is_admin: false }),
    );

    renderWithProviders(<XCallbackPage />);

    expect(
      await screen.findByText(/you can store up to 10 accounts/i),
    ).toBeInTheDocument();
    // The account swap is undone, not just reported.
    expect(listStoredAccounts().map((a) => a.userId)).toEqual(
      existing.map((a) => a.userId),
    );
    expect(getAuthToken()).toBe(existing[0].token);
    expect(location.replace).not.toHaveBeenCalled();
  });

  it("lets an under-cap add-account through", async () => {
    seedStoredAccounts([makeStoredAccount({ userId: "user-a" })], "user-a");
    stashAddAccountSnapshot();
    svc.completeXLogin.mockResolvedValue({
      status: "authenticated",
      access_token: "jwt-b",
      is_new_user: false,
    });
    authSvc.getMe.mockResolvedValue(
      makeUser({ id: "user-b", email: "b@test.postory", is_admin: false }),
    );

    renderWithProviders(<XCallbackPage />);

    await waitFor(() => expect(location.replace).toHaveBeenCalledWith("/app"));
  });

  it("returns a denied authorization to the login page without calling the API", async () => {
    seedStoredAccounts([makeStoredAccount({ userId: "user-a" })], "user-a");
    stashAddAccountSnapshot();
    setSearchParams({ error: "access_denied" });

    renderWithProviders(<XCallbackPage />);

    await waitFor(() => expect(mockRouter.replace).toHaveBeenCalledWith("/login"));
    expect(svc.completeXLogin).not.toHaveBeenCalled();
    expect(consumeAddAccountSnapshot()).toBeNull();
  });

  // /register and /login read a marker left here as a Back
  // from X. Any answer from X drops it — a success and a denial alike.
  it.each([
    ["a sign-in", { code: "auth-code", state: "state-token" }],
    ["a denial", { error: "access_denied" }],
  ])("drops the X sign-in's same-tab marker on %s", async (_, params) => {
    svc.completeXLogin.mockResolvedValue({ status: "authenticated", access_token: "jwt", is_new_user: true });
    markSameTabLaunch("x", "direct", "x_signup");
    setSearchParams(params);

    renderWithProviders(<XCallbackPage />);

    await waitFor(() => expect(window.sessionStorage.getItem("postory_oauth_same_tab_launch")).toBeNull());
  });
});

describe("X login callback — a reload of a spent code", () => {
  // Another tab's sign-in reloads this one (AuthContext's storage listener);
  // the callback URL still carries the code this tab already sent.
  it("sends a signed-in browser to the app without re-posting the code", async () => {
    markXLoginCodeSpent("auth-code");
    setAuthToken("jwt-from-other-tab");

    renderWithProviders(<XCallbackPage />);

    await waitFor(() => expect(location.replace).toHaveBeenCalledWith("/app"));
    expect(svc.completeXLogin).not.toHaveBeenCalled();
    expect(ready.capture).not.toHaveBeenCalledWith("x_login_failed", expect.anything());
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("sends a signed-out browser to sign in without re-posting the code", async () => {
    markXLoginCodeSpent("auth-code");

    renderWithProviders(<XCallbackPage />);

    await waitFor(() => expect(mockRouter.replace).toHaveBeenCalledWith("/login"));
    expect(svc.completeXLogin).not.toHaveBeenCalled();
    expect(location.replace).not.toHaveBeenCalled();
    expect(ready.capture).not.toHaveBeenCalledWith("x_login_failed", expect.anything());
  });

  it("exchanges a fresh code and remembers it as spent", async () => {
    markXLoginCodeSpent("older-code");
    setAuthToken("jwt-existing");
    svc.completeXLogin.mockResolvedValue({
      status: "authenticated",
      access_token: "jwt",
      is_new_user: false,
    });

    renderWithProviders(<XCallbackPage />);

    await waitFor(() => expect(location.replace).toHaveBeenCalledWith("/app"));
    expect(svc.completeXLogin).toHaveBeenCalledWith("auth-code", "state-token");
    expect(window.sessionStorage.getItem("x_login_code_spent")).toBe("auth-code");
  });
});

describe("X login callback — a suspended X account", () => {
  const suspended = () =>
    new ApiError(400, {
      code: "x_account_suspended",
      message:
        "This X account is suspended, so X won't let Postory sign you in with it. You can still sign up with Google or email.",
    });




  it("promises no sign-up and shows only the sign-in link when registration is closed", async () => {
    authSvc.getRegistrationStatus.mockResolvedValue({ registration_enabled: false });
    svc.completeXLogin.mockRejectedValue(suspended());

    renderWithProviders(<XCallbackPage />);

    expect(
      await screen.findByText(/already have a postory account\?/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        /^This X account is suspended, so X won't share it with Postory\.$/,
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/sign up/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Email")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /^sign in$/i })).toHaveAttribute(
      "href",
      "/login",
    );
    expect(
      screen.queryByRole("button", { name: /continue with google/i }),
    ).not.toBeInTheDocument();
  });

  it("holds the form's place while registration status loads", async () => {
    authSvc.getRegistrationStatus.mockReturnValue(new Promise(() => {}));
    svc.completeXLogin.mockRejectedValue(suspended());

    renderWithProviders(<XCallbackPage />);

    expect(
      await screen.findByTestId("x-suspended-form-placeholder"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /^sign in$/i })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Email")).not.toBeInTheDocument();
  });



  it("clears the stashed context on a successful sign-in too", async () => {
    stashXSignInContext({ next: "/calendar", ref: "blog" });
    svc.completeXLogin.mockResolvedValue({
      status: "authenticated",
      access_token: "jwt",
      is_new_user: false,
    });

    renderWithProviders(<XCallbackPage />);

    await waitFor(() => expect(location.replace).toHaveBeenCalledWith("/app"));
    expect(consumeXSignInContext()).toBeNull();
  });

  it("tracks the code beside the human message, not the JSON string", async () => {
    authSvc.getRegistrationStatus.mockResolvedValue({ registration_enabled: true });
    svc.completeXLogin.mockRejectedValue(suspended());

    renderWithProviders(<XCallbackPage />);
    await screen.findByText("X won't let this account sign in");

    expect(ready.capture).toHaveBeenCalledWith("x_login_failed", {
      phase: "callback",
      status: 400,
      detail:
        "This X account is suspended, so X won't let Postory sign you in with it. You can still sign up with Google or email.",
      code: "x_account_suspended",
    });
  });

  it("still shows the screen when the capture throws", async () => {
    authSvc.getRegistrationStatus.mockResolvedValue({ registration_enabled: true });
    ready.capture.mockImplementationOnce(() => {
      throw new Error("analytics down");
    });
    svc.completeXLogin.mockRejectedValue(suspended());

    renderWithProviders(<XCallbackPage />);

    expect(
      await screen.findByText("X won't let this account sign in"),
    ).toBeInTheDocument();
  });

  it("keeps today's card for any other refusal, with code null", async () => {
    svc.completeXLogin.mockRejectedValue(
      new ApiError(400, "Invalid or expired authorization. Please try again."),
    );

    renderWithProviders(<XCallbackPage />);

    expect(
      await screen.findByText("We couldn't finish signing you in"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Invalid or expired authorization. Please try again."),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /back to sign in/i })).toHaveAttribute(
      "href",
      "/login",
    );
    expect(ready.capture).toHaveBeenCalledWith("x_login_failed", {
      phase: "callback",
      status: 400,
      detail: "Invalid or expired authorization. Please try again.",
      code: null,
    });
  });

  it("keeps today's card when the sign-in began as add-account", async () => {
    seedStoredAccounts([makeStoredAccount({ userId: "user-a" })], "user-a");
    stashAddAccountSnapshot();
    svc.completeXLogin.mockRejectedValue(suspended());

    renderWithProviders(<XCallbackPage />);

    expect(
      await screen.findByText("We couldn't finish signing you in"),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/so X won't let Postory sign you in with it/),
    ).toBeInTheDocument();
    expect(consumeAddAccountSnapshot()).toBeNull();
  });

  it("keeps today's card for an admin whose add-account snapshot expired", async () => {
    window.sessionStorage.setItem(
      "postory_add_account_redirect",
      JSON.stringify({
        previousToken: "old",
        previousAccounts: [],
        createdAt: Date.now() - 60 * 60 * 1000,
      }),
    );
    authSvc.getRegistrationStatus.mockResolvedValue({ registration_enabled: true });
    svc.completeXLogin.mockRejectedValue(suspended());

    renderWithProviders(<XCallbackPage />);

    expect(
      await screen.findByText("We couldn't finish signing you in"),
    ).toBeInTheDocument();
    expect(screen.queryByLabelText("Email")).not.toBeInTheDocument();
    expect(window.sessionStorage.getItem("postory_add_account_redirect")).toBeNull();
  });
});
