/** The first account of an own server takes its setup code (back: services/owner.py). */
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";

import { ApiError } from "@/services/api";
import { renderWith } from "@/test/render/providers";

const authApi = vi.hoisted(() => ({ register: vi.fn() }));
vi.mock("@/services/auth", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/auth")>()),
  register: authApi.register,
}));

import { RegisterForm } from "./RegisterForm";

it("asks for the code, offers no Google or X, and says when the code is wrong", async () => {
  authApi.register.mockRejectedValue(new ApiError(403, { code: "owner_code_refused", message: "no" }));
  renderWith(<RegisterForm needsOwnerCode withoutTrial />, { auth: true });
  expect(screen.queryByRole("button", { name: /Google|with X/ })).toBeNull();

  await userEvent.type(screen.getByLabelText("Email"), "me@example.com");
  await userEvent.type(screen.getByLabelText("Password"), "Str0ng!pass");
  await userEvent.type(screen.getByLabelText("Setup code"), " abc ");
  await userEvent.click(screen.getByRole("button", { name: "Create account" }));

  expect((await screen.findByTestId("register-error")).textContent).toContain("This setup code is not right");
  expect(authApi.register.mock.calls[0][0].owner_code).toBe("abc");
});

it("asks for the code after a refusal, where the status could not be read", async () => {
  authApi.register.mockRejectedValue(new ApiError(403, { code: "owner_code_refused", message: "no" }));
  renderWith(<RegisterForm withoutTrial />, { auth: true });
  await userEvent.type(screen.getByLabelText("Email"), "me@example.com");
  await userEvent.type(screen.getByLabelText("Password"), "Str0ng!pass");
  await userEvent.click(screen.getByRole("button", { name: "Create account" }));
  expect(await screen.findByLabelText("Setup code")).toBeTruthy();
});

it("asks nobody else for a code", () => {
  renderWith(<RegisterForm />, { auth: true });
  expect(screen.queryByLabelText("Setup code")).toBeNull();
});
