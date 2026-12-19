/**
 * Guards on the render wrappers.
 *
 * The intl wrapper's `onError: throw` is the only thing in the suite that
 * catches a missing translation key, and `renderWithAuth` is the seam twelve
 * suites drive their components through — both must keep working.
 */
import { describe, expect, it, vi } from "vitest";
import { FormattedMessage } from "react-intl";

import { useAuth } from "@/hooks/useAuth";
import { useReferenceData } from "@/hooks/useReferenceData";

import { renderWithProviders, screen } from "./render";
import { renderWith, makeAuthValue } from "./render/providers";
import { renderAnonymous, renderWithAuth, renderWhileAuthLoading } from "./render/auth";
import { makeAdminUser, makeBannedUser, makeUser } from "./factories/user";
import { makeReferenceData } from "./factories/reference";
import { mockNavigation, setPathname, setSearchParams } from "./setup";

function AuthProbe() {
  const { user, isAuthenticated, isLoading, userStatus } = useAuth();
  return (
    <div>
      <span data-testid="email">{user?.email ?? "none"}</span>
      <span data-testid="authed">{String(isAuthenticated)}</span>
      <span data-testid="loading">{String(isLoading)}</span>
      <span data-testid="status">{userStatus?.type ?? "ok"}</span>
    </div>
  );
}

function ReferenceProbe() {
  const { data } = useReferenceData();
  return <span data-testid="modes">{data?.modes.length ?? -1}</span>;
}

describe("renderWithProviders", () => {
  it("renders the REAL en.json copy, not the inline defaultMessage", () => {
    // Proves the catalogue is genuinely loaded: the id resolves to the
    // translated string and the (deliberately different) defaultMessage loses.
    renderWithProviders(<FormattedMessage id="common.loading" defaultMessage="__fallback__" />);
    expect(screen.getByText("Loading...")).toBeInTheDocument();
  });

  it("throws on an id that exists in NO catalogue and has no fallback", () => {
    // This is what makes a typo'd or deleted key a test failure instead of a
    // raw id rendered at the user. (The app's own provider only warns.)
    expect(() => renderWithProviders(<FormattedMessage id="totally.missing.key" />)).toThrow();
  });

  it("does NOT provide AuthContext — the default wrapper stays light", () => {
    // Keeps the common case from dragging in the API client and Analytics.
    expect(() => renderWithProviders(<AuthProbe />)).toThrow(/useAuth must be used/);
  });
});

describe("renderWithAuth", () => {
  it("provides a signed-in user by default so useAuth() works", () => {
    renderWithAuth(<AuthProbe />);
    expect(screen.getByTestId("authed")).toHaveTextContent("true");
    expect(screen.getByTestId("loading")).toHaveTextContent("false");
  });

  it("passes the given user straight through", () => {
    const user = makeAdminUser({ email: "admin@test.postory" });
    renderWithAuth(<AuthProbe />, { user });
    expect(screen.getByTestId("email")).toHaveTextContent("admin@test.postory");
  });

  it("derives userStatus from a blocked account, matching the real provider", () => {
    // Components branch on `userStatus`, not on `user.status`; a wrapper that
    // left it null would make every ban-banner test silently useless.
    renderWithAuth(<AuthProbe />, { user: makeBannedUser() });
    expect(screen.getByTestId("status")).toHaveTextContent("banned");
  });

  it("renderAnonymous gives a signed-out session", () => {
    renderAnonymous(<AuthProbe />);
    expect(screen.getByTestId("authed")).toHaveTextContent("false");
    expect(screen.getByTestId("email")).toHaveTextContent("none");
  });

  it("renderWhileAuthLoading gives the pre-hydration branch", () => {
    renderWhileAuthLoading(<AuthProbe />);
    expect(screen.getByTestId("loading")).toHaveTextContent("true");
  });

  it("exposes the context value so action spies are assertable", async () => {
    const logout = vi.fn();
    const { auth } = renderWith(<AuthProbe />, { auth: { user: makeUser(), logout } });
    auth.logout();
    expect(logout).toHaveBeenCalledTimes(1);
  });
});

describe("makeAuthValue", () => {
  it("defaults isAuthenticated to user !== null, like the real provider", () => {
    expect(makeAuthValue({ user: makeUser() }).isAuthenticated).toBe(true);
    expect(makeAuthValue({ user: null }).isAuthenticated).toBe(false);
  });
});

describe("renderWith referenceData", () => {
  it("provides the reference catalogs when asked", () => {
    renderWith(<ReferenceProbe />, { referenceData: true });
    // From the fixture, not restated — retiring a product mode broke a hardcoded 4.
    expect(screen.getByTestId("modes")).toHaveTextContent(
      String(makeReferenceData().modes.length),
    );
  });

  it("omits the provider unless requested", () => {
    expect(() => renderWith(<ReferenceProbe />)).toThrow(/useReferenceData must be used/);
  });
});

describe("navigation stubs", () => {
  it("lets a test set the pathname and search params before rendering", () => {
    setPathname("/app/calendar");
    setSearchParams({ view: "week" });
    expect(mockNavigation.pathname).toBe("/app/calendar");
    expect(mockNavigation.searchParams.get("view")).toBe("week");
  });

  it("resets between tests, so a leaked query param cannot change a branch", () => {
    expect(mockNavigation.pathname).toBe("/");
    expect(mockNavigation.searchParams.get("view")).toBeNull();
  });
});
