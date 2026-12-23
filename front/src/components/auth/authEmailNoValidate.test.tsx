/**
 * The auth email forms leave validation to zod (`noValidate`): without it the
 * browser's native type="email" check stops "name@" with its own bubble —
 * invisible on mobile — and our inline message never shows (
 * as did for RegisterForm).
 */
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { renderWith } from "@/test/render/providers";

const authApi = vi.hoisted(() => ({ forgotPassword: vi.fn() }));
vi.mock("@/services/auth", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/auth")>()),
  forgotPassword: authApi.forgotPassword,
}));

import { ForgotPasswordForm } from "./ForgotPasswordForm";
import { LoginForm } from "./LoginForm";

describe("auth email forms — zod is the one validation authority", () => {
  it("LoginForm: 'name@' shows our message and sends nothing", async () => {
    const login = vi.fn();
    renderWith(<LoginForm />, { auth: { login } });
    const email = screen.getByPlaceholderText("you@example.com");
    expect(email).toHaveAttribute("type", "email");
    expect(email.closest("form")).toHaveAttribute("novalidate");

    await userEvent.type(email, "name@");
    await userEvent.type(screen.getByPlaceholderText("Enter your password"), "whatever1");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByText("Invalid email address")).toBeInTheDocument();
    expect(login).not.toHaveBeenCalled();
  });

  it("ForgotPasswordForm: 'name@' shows our message and sends nothing", async () => {
    renderWith(<ForgotPasswordForm sent={false} onSent={vi.fn()} />, { auth: true });
    const email = screen.getByPlaceholderText("you@example.com");
    expect(email).toHaveAttribute("type", "email");
    expect(email.closest("form")).toHaveAttribute("novalidate");

    await userEvent.type(email, "name@");
    await userEvent.click(screen.getByRole("button", { name: "Send reset link" }));

    expect(await screen.findByText("Invalid email address")).toBeInTheDocument();
    expect(authApi.forgotPassword).not.toHaveBeenCalled();
  });
});
