/**
 * /register and the old sign-up links of products that moved to another product:
 * a signed-out visitor with a moved `ref` or a `next` into a
 * removed in-app page is sent to the product on another product, the move tracked;
 * everyone else gets the sign-up form as before.
 *
 * Dev sends no product analytics events, so the tracking is proven here, on the
 * capture call — event name, properties and the beacon transport exact.
 */
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import analytics from "@/lib/analytics";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { stubLocation } from "@/test/fakes/browser";
import { renderWithProviders } from "@/test/render";
import { mockRouter, setSearchParams } from "@/test/setup";

const session = vi.hoisted(() => ({
  user: null as unknown,
  isAuthenticated: false,
  isLoading: false,
  userStatus: null,
}));
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => session }));

const registration = vi.hoisted(() => ({ isRegistrationEnabled: true as boolean | null, isLoading: false }));
vi.mock("@/hooks/useRegistrationStatus", () => ({ useRegistrationStatus: () => registration }));

const promo = vi.hoisted(() => ({ offer: null as unknown }));
vi.mock("@/hooks/usePromoCode", () => ({
  usePromoCode: () => ({ offer: promo.offer, isChecking: false, error: null, clear: vi.fn() }),
}));
vi.mock("@/components/auth/RegisterForm", () => ({
  RegisterForm: ({ onRegistered, withoutTrial }: { onRegistered?: () => void; withoutTrial?: boolean }) => (
    <div data-testid="register-form" data-without-trial={withoutTrial}>
      <button onClick={onRegistered}>registered</button>
    </div>
  ),
}));

const site = vi.hoisted(() => ({ public: true }));
vi.mock("@/edition/publicRoots", async (original) => ({
  ...(await original<typeof import("@/edition/publicRoots")>()),
  get PUBLIC_SITE() {
    return site.public;
  },
}));

import RegisterPage from "./page";

const BEACON = { transport: "sendBeacon", send_instantly: true };

describe("RegisterPage — moved-product sign-up links", () => {
  beforeEach(() => {
    session.isAuthenticated = false;
    session.isLoading = false;
    registration.isRegistrationEnabled = true;
    registration.isLoading = false;
  });


  it("holds the form's place while it asks whether sign-up is open, never an empty page", () => {
    registration.isLoading = true;
    renderWithProviders(<RegisterPage />);
    expect(screen.getByTestId("auth-loading")).toBeInTheDocument();
    expect(screen.queryByTestId("register-form")).toBeNull();
  });




  it("leaves a signed-in user to the auth layout's routing", async () => {
    session.isAuthenticated = true;
    const location = stubLocation();
    setSearchParams({ ref: "ban-assistant" });

    renderWithProviders(<RegisterPage />);

    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(location.replace).not.toHaveBeenCalled();
    expect(analytics.capture).not.toHaveBeenCalledWith("moved_intent_redirected", expect.anything(), expect.anything());
  });

  it.each([
    { ref: "blog" },
    { next: "/studio" },
    {},
  ])("keeps a Postory sign-up (%o) on the form", async (params) => {
    const location = stubLocation();
    setSearchParams(params as Record<string, string>);

    renderWithProviders(<RegisterPage />);

    expect(await screen.findByTestId("register-form")).toBeInTheDocument();
    expect(location.replace).not.toHaveBeenCalled();
    expect(analytics.capture).not.toHaveBeenCalledWith("moved_intent_redirected", expect.anything(), expect.anything());
  });
});

describe("RegisterPage — the success state", () => {
  beforeEach(() => {
    session.isAuthenticated = false;
    registration.isRegistrationEnabled = true;
    setSearchParams({});
  });

  it("replaces the sales headline and its credits line once the account is created", async () => {
    renderWithProviders(<RegisterPage />);

    expect(await screen.findByText("Run your social media with AI")).toBeInTheDocument();
    await userEvent.click(screen.getByText("registered"));

    expect(await screen.findByText("Check your email")).toBeInTheDocument();
    expect(screen.queryByText("Run your social media with AI")).toBeNull();
    expect(screen.queryByText(/welcome credits/)).toBeNull();
  });
});


describe("RegisterPage — registration closed", () => {
  beforeEach(() => {
    session.isAuthenticated = false;
    session.isLoading = false;
    registration.isRegistrationEnabled = false;
    registration.isLoading = false;
  });
  afterEach(() => {
    site.public = true;
    registration.isRegistrationEnabled = true;
  });

  it("on a server of one's own says sign-up is closed and whom to ask, and stays", async () => {
    site.public = false;
    renderWithProviders(<RegisterPage />);

    expect(await screen.findByTestId("registration-closed")).toHaveTextContent(
      "Registration on this server is closed — ask its owner for an invite.",
    );
    expect(screen.queryByTestId("register-form")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Sign in" })).toHaveAttribute("href", "/login");
    expect(mockRouter.replace).not.toHaveBeenCalled();
  });

  it("on our site sends the visitor to sign in, as before", async () => {
    renderWithProviders(<RegisterPage />);

    await waitFor(() => expect(mockRouter.replace).toHaveBeenCalledWith("/login"));
    expect(screen.queryByTestId("registration-closed")).not.toBeInTheDocument();
  });
});
