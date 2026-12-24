/**
 * The authenticated route-group layouts are the ONLY client-side gate in
 * front of every private surface. There is no middleware in this app, so a
 * layout that forgets its check renders the dashboard to a signed-out or banned
 * visitor and nothing logs a line about it.
 *
 * The sidebar/top-bar chrome is stubbed: it belongs to the FE component sections
 * and mounting it here would test their rendering, not this file's gate.
 */
import { screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { renderWithProviders } from "@/test/render";
import { makeAuthValue, type AuthOptions } from "@/test/render/providers";
import { makeBannedUser, makeStoredAccount, makeUser } from "@/test/factories/user";
import { mockRouter, setPathname, setSearchParams } from "@/test/setup";
import { AuthContext } from "@/contexts/AuthContext";

vi.mock("@/components/layout/AppSidebar", () => ({
  AppSidebar: () => <div data-testid="app-sidebar" />,
}));
vi.mock("@/components/layout/topbar/TopBarFrame", () => ({
  TopBarFrame: () => <div data-testid="app-header" />,
}));
vi.mock("@/components/auth/AuthShowcase", () => ({
  AuthShowcase: () => <div data-testid="auth-showcase" />,
}));
// Same reason as the sidebar/header above: it is chrome the authenticated
// layouts mount, and it brings its own billing-fetch dependencies that this
// file deliberately does not provide. Its behaviour (which banner
// wins, when it shows, whether it fetches at all) is pinned in
// BillingStatusBanners.test.tsx / PaymentIssueBanner.test.tsx.
vi.mock("@/components/billing/BillingStatusBanners", () => ({
  BillingStatusBanners: () => <div data-testid="billing-status-banners" />,
}));
vi.mock("@/components/billing/PaymentIssueBanner", () => ({
  PaymentIssueBanner: () => <div data-testid="payment-issue-banner" />,
}));

import ProtectedLayout from "./[lang]/(protected)/layout";
import AuthLayout from "./[lang]/(auth)/layout";
import SettingsLayout from "./[lang]/settings/layout";

const CHILD = <p>protected content</p>;

function renderLayout(
  Layout: (props: { children: ReactNode }) => ReactNode,
  auth: AuthOptions = {},
) {
  const value = makeAuthValue(auth);
  // The real IntlProvider: AppShell's ShellFrame calls `useIntl()` since
  // and without a provider every sidebar-shell render throws.
  return renderWithProviders(
    <AuthContext.Provider value={value}>
      <Layout>{CHILD}</Layout>
    </AuthContext.Provider>,
  );
}

/** The two near-identical `isLoading -> spinner, !auth -> /login` layouts. */
const SIDEBAR_LAYOUTS = [
  ["(protected)", ProtectedLayout],
  ["settings", SettingsLayout],
] as const;

describe.each(SIDEBAR_LAYOUTS)("%s layout — auth gate", (_name, Layout) => {
  it("shows a spinner while the session is still resolving and redirects nobody", () => {
    renderLayout(Layout, { user: null, isLoading: true });

    expect(screen.getByText("Loading...")).toBeInTheDocument();
    expect(screen.queryByText("protected content")).not.toBeInTheDocument();
    expect(mockRouter.replace).not.toHaveBeenCalled();
  });

  it("sends a signed-out visitor to /login exactly once and renders no content", () => {
    renderLayout(Layout, { user: null });

    expect(mockRouter.replace).toHaveBeenCalledExactlyOnceWith("/login");
    expect(screen.queryByText("protected content")).not.toBeInTheDocument();
  });

  it("keeps the page a signed-out visitor asked for as next", () => {
    window.history.pushState({}, "", "/followers?utm_source=email");
    try {
      renderLayout(Layout, { user: null });
      expect(mockRouter.replace).toHaveBeenCalledExactlyOnceWith(
        "/login?next=%2Ffollowers%3Futm_source%3Demail",
      );
    } finally {
      window.history.pushState({}, "", "/");
    }
  });

  it("renders the children inside the sidebar shell for a signed-in user", () => {
    renderLayout(Layout, { user: makeUser() });

    expect(screen.getByText("protected content")).toBeInTheDocument();
    expect(screen.getByTestId("app-sidebar")).toBeInTheDocument();
    expect(mockRouter.replace).not.toHaveBeenCalled();
  });


  it("keeps a deliberate read-only signup exit out of welcome on later visits", () => {
    renderLayout(Layout, {
      user: makeUser({ onboarding_checklist: { signup_welcome: "skipped" } }),
    });

    expect(screen.getByText("protected content")).toBeInTheDocument();
    expect(mockRouter.replace).not.toHaveBeenCalledWith("/welcome");
  });
});

describe("welcome OAuth callback exception", () => {
  it.each(["/accounts/x/callback", "/accounts/threads/callback"])(
    "lets %s exchange its one-time code before redirecting",
    (pathname) => {
      setPathname(pathname);
      renderLayout(ProtectedLayout, {
        user: makeUser({ onboarding_checklist: { signup_welcome: "pending" } }),
      });

      expect(screen.getByText("protected content")).toBeInTheDocument();
      expect(mockRouter.replace).not.toHaveBeenCalledWith("/welcome");
    },
  );
});

// Every API behind (protected) except the agent's refuses an unverified email,
// so those pages only 401. The layout sends the user to /app (its attention strip
// names the next step) and mounts no page meanwhile, so nothing fetches.
describe("(protected) unverified-email gate", () => {
  it.each(["/drafts", "/calendar", "/accounts", "/studio/abc", "/studio/format"])(
    "sends an unverified user on %s to /app and renders no page",
    (pathname) => {
      setPathname(pathname);
      renderLayout(ProtectedLayout, { user: makeUser({ is_email_verified: false }) });

      expect(mockRouter.replace).toHaveBeenCalledExactlyOnceWith("/app");
      expect(screen.queryByText("protected content")).not.toBeInTheDocument();
    },
  );

  it.each(["/app"])(
    "lets an unverified user use %s, which guards itself",
    (pathname) => {
      setPathname(pathname);
      renderLayout(ProtectedLayout, { user: makeUser({ is_email_verified: false }) });

      expect(screen.getByText("protected content")).toBeInTheDocument();
      expect(mockRouter.replace).not.toHaveBeenCalled();
    },
  );

  it("renders the page for a verified user", () => {
    setPathname("/drafts");
    renderLayout(ProtectedLayout, { user: makeUser({ is_email_verified: true }) });

    expect(screen.getByText("protected content")).toBeInTheDocument();
    expect(mockRouter.replace).not.toHaveBeenCalled();
  });

});

describe("banned-account gate", () => {
  it("(protected) replaces the whole app with the ban notice", () => {
    renderLayout(ProtectedLayout, { user: makeBannedUser() });

    expect(screen.getByText("Your account has been banned")).toBeInTheDocument();
    expect(screen.queryByText("protected content")).not.toBeInTheDocument();
  });

  it("(auth) replaces the login form with the ban notice", () => {
    renderLayout(AuthLayout, { user: makeBannedUser() });

    expect(screen.getByText("Your account has been banned")).toBeInTheDocument();
    expect(screen.queryByText("protected content")).not.toBeInTheDocument();
  });

  // /app lives in `(protected)` since it became the agent's start page, so it
  // explains the ban like every other signed-in page — not its own layout.
  it("(protected) explains the restriction on /app too", () => {
    setPathname("/app");
    renderLayout(ProtectedLayout, { user: makeBannedUser() });

    expect(screen.getByText("Your account has been banned")).toBeInTheDocument();
    expect(screen.queryByText("protected content")).not.toBeInTheDocument();
  });

  // BUG (live): `settings` still gates on `isAuthenticated` alone, so a banned
  // user who navigates straight there gets the real surface. Pinned so the fix
  // is a deliberate, visible change to this table — flip the expectation to
  // `getByText("Your account has been banned")` when the check is added.
  it.each([
    ["settings", SettingsLayout],
  ] as const)("%s layout currently still renders content to a banned user", (_name, Layout) => {
    renderLayout(Layout, { user: makeBannedUser() });

    expect(screen.getByText("protected content")).toBeInTheDocument();
  });

});

describe("(auth) layout", () => {
  it("sends an already-signed-in visitor to the app", async () => {
    renderLayout(AuthLayout, { user: makeUser() });

    await waitFor(() => expect(mockRouter.replace).toHaveBeenCalledWith("/app"));
    // A push would leave /login under /app, and Back would bounce straight back.
    expect(mockRouter.push).not.toHaveBeenCalled();
  });

  it.each([["/register"], ["/login"]])(
    "sends a signed-in visitor on %s to the feature its ?next= names",
    async (path) => {
      setPathname(path);
      setSearchParams({ ref: "blog", next: "/ban-assistant" });
      renderLayout(AuthLayout, { user: makeUser() });

      await waitFor(() =>
        expect(mockRouter.replace).toHaveBeenCalledExactlyOnceWith("/ban-assistant"),
      );
      expect(mockRouter.push).not.toHaveBeenCalled();
    },
  );

  it.each([["//evil.com"], ["/\\evil.com"], ["https://evil.com"]])(
    "ignores an unsafe ?next=%s and sends a signed-in visitor to the app",
    async (next) => {
      setPathname("/register");
      setSearchParams({ next });
      renderLayout(AuthLayout, { user: makeUser() });

      await waitFor(() => expect(mockRouter.replace).toHaveBeenCalledWith("/app"));
      expect(mockRouter.replace).toHaveBeenCalledTimes(1);
    },
  );



  it("stays put in add-account mode, where being signed in is the point", async () => {
    setSearchParams({ addAccount: "1" });

    renderLayout(AuthLayout, {
      user: makeUser(),
      storedAccounts: [makeStoredAccount()],
    });

    await waitFor(() => expect(screen.getByText("protected content")).toBeInTheDocument());
    expect(mockRouter.replace).not.toHaveBeenCalled();
    const back = screen.getByRole("link", { name: "Back to app" });
    expect(back).toHaveAttribute("href", "/app");
  });

  it("bounces a hand-typed ?addAccount=1 to the app when the browser keeps no account", async () => {
    setSearchParams({ addAccount: "1" });

    renderLayout(AuthLayout, { user: makeUser(), storedAccounts: [] });

    await waitFor(() => expect(mockRouter.replace).toHaveBeenCalledWith("/app"));
  });

  it("lets an authenticated unverified user open their verification link", async () => {
    setPathname("/verify-email");

    renderLayout(AuthLayout, {
      user: makeUser({ is_email_verified: false }),
    });

    await waitFor(() =>
      expect(screen.getByText("protected content")).toBeInTheDocument(),
    );
    expect(mockRouter.replace).not.toHaveBeenCalled();
  });

  it.each(["/reset-password", "/forgot-password"])(
    "keeps a signed-in person on %s: an emailed reset link, and the way to a new one",
    async (path) => {
      setPathname(path);

      renderLayout(AuthLayout, { user: makeUser() });

      await waitFor(() => expect(screen.getByText("protected content")).toBeInTheDocument());
      expect(mockRouter.replace).not.toHaveBeenCalled();
    },
  );


  it("holds the form's place while loading, and the showcase never flashes", () => {
    renderLayout(AuthLayout, { user: null, isLoading: true });

    expect(screen.getByTestId("auth-loading")).toBeInTheDocument();
    expect(screen.queryByText("protected content")).not.toBeInTheDocument();
    expect(screen.queryByText("Loved by creators")).not.toBeInTheDocument();
  });
});
