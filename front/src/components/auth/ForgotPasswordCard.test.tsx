/** The request sent: the card's one title says so, and what it asked for before is gone. A failed one keeps the form. */
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";

import { renderWith } from "@/test/render/providers";

const { forgotPassword } = vi.hoisted(() => ({ forgotPassword: vi.fn() }));
vi.mock("@/services/auth", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/services/auth")>()), forgotPassword }));

import { ForgotPasswordCard } from "./ForgotPasswordCard";

const send = async () => {
  await userEvent.type(screen.getByPlaceholderText("you@example.com"), "me@example.com");
  await userEvent.click(screen.getByRole("button", { name: "Send reset link" }));
};

it("turns its title to the email once the link went out", async () => {
  forgotPassword.mockResolvedValueOnce(undefined);
  renderWith(<ForgotPasswordCard />, { auth: true });
  await send();
  expect(await screen.findByRole("status")).toHaveTextContent("If an account exists with that email address");
  expect(screen.getAllByText("Check your email")).toHaveLength(1);
  expect(screen.queryByText("Forgot password?")).toBeNull();
  expect(screen.queryByText("Enter your email and we'll send you a reset link")).toBeNull();
});

it("keeps the form and its title when the request fails", async () => {
  forgotPassword.mockRejectedValueOnce(new Error("down"));
  renderWith(<ForgotPasswordCard />, { auth: true });
  await send();
  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(screen.getByText("Forgot password?")).toBeInTheDocument();
});
