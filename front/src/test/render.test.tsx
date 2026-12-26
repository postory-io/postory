/**
 * Guards on the render wrappers.
 *
 * The intl wrapper's `onError: throw` is the only thing in the suite that
 * catches a missing translation key, and `renderWithAuth` is the seam twelve
 * suites drive their components through — both must keep working.
 */
import { describe, expect, it } from "vitest";
import { FormattedMessage } from "react-intl";

import { useAuth } from "@/hooks/useAuth";

import { renderWithProviders, screen } from "./render";
import { renderWithAuth } from "./render/auth";
import { makeBannedUser } from "./factories/user";
import { mockNavigation, setPathname, setSearchParams } from "./setup";

function AuthProbe() {
  const { userStatus } = useAuth();
  return <span data-testid="status">{userStatus?.type ?? "ok"}</span>;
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
});

describe("renderWithAuth", () => {
  it("derives userStatus from a blocked account, matching the real provider", () => {
    // Components branch on `userStatus`, not on `user.status`; a wrapper that
    // left it null would make every ban-banner test silently useless.
    renderWithAuth(<AuthProbe />, { user: makeBannedUser() });
    expect(screen.getByTestId("status")).toHaveTextContent("banned");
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
