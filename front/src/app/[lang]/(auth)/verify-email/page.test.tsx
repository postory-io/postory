import { StrictMode } from "react";
import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { renderWith } from "@/test/render/providers";
import { stubLocation } from "@/test/fakes/browser";
import { makeUser } from "@/test/factories/user";
import { ApiError } from "@/services/api";
import { setPassword, verifyEmail } from "@/services/auth";
import VerifyEmailPage from "./page";

vi.mock("@/services/auth", () => ({ verifyEmail: vi.fn(), setPassword: vi.fn() }));

const spent = () => new ApiError(404, "Invalid or expired verification token");

function navigateHash(hash: string) {
  act(() => {
    window.history.replaceState(null, "", `/verify-email${hash}`);
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });
}

afterEach(() => {
  window.history.replaceState(null, "", "/");
  vi.clearAllMocks();
});

it("accepts a replacement link in the same tab and verifies each new token once", async () => {
  window.history.replaceState(null, "", "/verify-email");
  vi.mocked(verifyEmail).mockRejectedValueOnce(new Error("expired"))
    .mockImplementationOnce(() => new Promise(() => {}));

  renderWith(<StrictMode><VerifyEmailPage /></StrictMode>, { auth: true });
  expect(await screen.findByTestId("verify-no-token")).toBeInTheDocument();

  navigateHash("#token=expired");
  expect(await screen.findByTestId("verify-error")).toBeInTheDocument();
  expect(window.location.hash).toBe("");

  navigateHash("#ordinary-anchor");
  expect(screen.getByTestId("verify-error")).toBeInTheDocument();
  expect(window.location.hash).toBe("#ordinary-anchor");

  navigateHash("#token=fresh");
  expect(screen.getByText("Verifying email")).toBeInTheDocument();
  expect(window.location.hash).toBe("");
  expect(vi.mocked(verifyEmail).mock.calls).toEqual([["expired"], ["fresh"]]);
});

it("sends a signed-in, verified viewer of a spent link on instead of a failure card", async () => {
  const location = stubLocation("http://localhost:3000/verify-email#token=used");
  vi.mocked(verifyEmail).mockRejectedValueOnce(spent());

  renderWith(<VerifyEmailPage />, { auth: { user: makeUser({ is_email_verified: true }) } });

  await waitFor(() => expect(location.replace).toHaveBeenCalledWith("/app"));
  expect(screen.queryByTestId("verify-error")).not.toBeInTheDocument();
});


it("shows no failure until auth has loaded", async () => {
  const location = stubLocation("http://localhost:3000/verify-email#token=used");
  vi.mocked(verifyEmail).mockRejectedValueOnce(spent());

  renderWith(<VerifyEmailPage />, { auth: { isLoading: true } });

  await waitFor(() => expect(verifyEmail).toHaveBeenCalled());
  expect(screen.getByText("Verifying email")).toBeInTheDocument();
  expect(screen.queryByTestId("verify-error")).not.toBeInTheDocument();
  expect(location.replace).not.toHaveBeenCalled();
});

it("tells a signed-out visitor the link was used or expired, with Sign in first", async () => {
  const location = stubLocation("http://localhost:3000/verify-email#token=used");
  vi.mocked(verifyEmail).mockRejectedValueOnce(spent());

  renderWith(<VerifyEmailPage />, { auth: true });

  expect(await screen.findByText("This link was already used or has expired")).toBeInTheDocument();
  expect(screen.queryByText("Verification failed")).not.toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Sign in" })).toHaveAttribute("href", "/login");
  expect(screen.getByRole("button", { name: "Resend verification email" })).toBeInTheDocument();
  expect(location.replace).not.toHaveBeenCalled();
});

it("tells anyone but the signed-in account itself where to open a confirmation link, and offers no new link", async () => {
  const location = stubLocation("http://localhost:3000/verify-email#token=confirm");
  vi.mocked(verifyEmail).mockRejectedValueOnce(new ApiError(
    403, "Open this link in the browser where you are signed in to this account.",
    { body: { detail: "Open this link in the browser where you are signed in to this account.", code: "sign_in_to_confirm" } },
  ));

  renderWith(<VerifyEmailPage />, { auth: { user: makeUser({ is_email_verified: true }) } });

  expect(await screen.findByText("Open this link in the browser where you are signed in to this account.")).toBeInTheDocument();
  expect(screen.queryByText("Request a new verification email")).not.toBeInTheDocument();
  expect(location.replace).not.toHaveBeenCalled();
});

it("asks for a new password where the link was opened outside the registering browser, then goes on", async () => {
  const location = stubLocation("http://localhost:3000/verify-email#token=elsewhere");
  vi.mocked(verifyEmail).mockResolvedValueOnce({
    access_token: "t", token_type: "bearer", requires_welcome: true, needs_password: true,
  });
  vi.mocked(setPassword).mockResolvedValueOnce({ message: "ok" });

  renderWith(<VerifyEmailPage />, { auth: true });

  expect(await screen.findByTestId("verify-set-password")).toBeInTheDocument();
  expect(location.replace).not.toHaveBeenCalled();
  const typed = { new_password: "An0ther-Passw0rd!", new_password_confirm: "An0ther-Passw0rd!" };
  fireEvent.change(screen.getByLabelText("New Password"), { target: { value: typed.new_password } });
  fireEvent.change(screen.getByLabelText("Confirm Password"), { target: { value: typed.new_password_confirm } });
  fireEvent.click(screen.getByRole("button", { name: "Set Password" }));

  await waitFor(() => expect(location.replace).toHaveBeenCalledWith("/welcome"));
  expect(vi.mocked(setPassword).mock.calls[0][0]).toEqual(typed);
});

it("lets them go on without a new password", async () => {
  const location = stubLocation("http://localhost:3000/verify-email#token=elsewhere");
  vi.mocked(verifyEmail).mockResolvedValueOnce({ access_token: "t", token_type: "bearer", needs_password: true });

  renderWith(<VerifyEmailPage />, { auth: true });

  fireEvent.click(await screen.findByRole("button", { name: "Skip for now" }));
  expect(location.replace).toHaveBeenCalledWith("/app");
  expect(setPassword).not.toHaveBeenCalled();
});
