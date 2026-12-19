/**
 * A sign-in refused as unverified offers a new link there and then: the first
 * letter may be lost or a day old, and /login is the page the person returns to.
 */
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/services/api";
import { renderWith } from "@/test/render/providers";

const authApi = vi.hoisted(() => ({ resendVerification: vi.fn() }));
vi.mock("@/services/auth", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/auth")>()),
  resendVerification: authApi.resendVerification,
}));

import { LoginForm } from "./LoginForm";

const RESEND = { name: "Resend verification email" };

async function signInUnverified() {
  const login = vi.fn().mockRejectedValue(
    new ApiError(403, "Email not verified", {
      body: { detail: "Email not verified", code: "email_not_verified" },
    }),
  );
  renderWith(<LoginForm />, { auth: { login } });
  await userEvent.type(screen.getByPlaceholderText("you@example.com"), "ann@example.com");
  await userEvent.type(screen.getByPlaceholderText("Enter your password"), "whatever1");
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
  await screen.findByTestId("login-unverified");
}

describe("LoginForm — an unverified address", () => {
  beforeEach(() => {
    authApi.resendVerification.mockReset();
  });

  it("sends a new link to the refused address, even after the field is edited", async () => {
    authApi.resendVerification.mockResolvedValue(undefined);
    await signInUnverified();
    await userEvent.type(screen.getByPlaceholderText("you@example.com"), "x");
    await userEvent.click(screen.getByRole("button", RESEND));

    expect(await screen.findByRole("status")).toHaveTextContent("Check your inbox for a new link");
    expect(authApi.resendVerification).toHaveBeenCalledWith("ann@example.com");
    expect(screen.queryByRole("button", RESEND)).not.toBeInTheDocument();
  });

  it("says it failed and leaves the button to press again", async () => {
    authApi.resendVerification.mockRejectedValue(new TypeError("Failed to fetch"));
    await signInUnverified();
    await userEvent.click(screen.getByRole("button", RESEND));

    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.getByRole("button", RESEND)).toBeEnabled();
  });
});
