/**
 * A mistyped sign-up address can be corrected: a hint for a known domain typo,
 * and a way back from "check your email" with the form still filled.
 */
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWith } from "@/test/render/providers";
import { suggestEmail } from "@/lib/emailTypo";

const authApi = vi.hoisted(() => ({ register: vi.fn() }));
vi.mock("@/services/auth", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/auth")>()),
  register: authApi.register,
}));

import { RegisterForm } from "./RegisterForm";

const email = () => screen.getByPlaceholderText("you@example.com") as HTMLInputElement;
const password = () => screen.getByPlaceholderText("Create a password") as HTMLInputElement;
const submit = () => screen.getByRole("button", { name: "Start free trial" });

beforeEach(() => {
  authApi.register.mockReset();
  authApi.register.mockResolvedValue({ is_email_verified: false });
});

describe("suggestEmail", () => {
  it("corrects only a known mistyped domain, keeping the name as typed", () => {
    expect(suggestEmail("Jane.Doe@GMIL.com")).toBe("Jane.Doe@gmail.com");
    for (const fine of ["a@gmail.com", "a@mail.com", "a@gmx.com", "a@hotmail.co.uk", "gmil.com", ""]) {
      expect(suggestEmail(fine)).toBeNull();
    }
  });
});

describe("RegisterForm — a mistyped address", () => {
  it("offers the right domain once the field is left, and takes it in one press", async () => {
    renderWith(<RegisterForm />, { auth: true });
    await userEvent.type(email(), "jane@gmail.co");
    expect(screen.queryByTestId("email-suggestion")).toBeNull();
    await userEvent.tab();
    await userEvent.click(screen.getByRole("button", { name: "jane@gmail.com" }));
    expect(email().value).toBe("jane@gmail.com");
  });

});
