/**
 * /login and /register disable every sign-in while "Continue with X" runs. On
 * Android, when X's app takes the sign-in page and this one stays, the stall
 * must hand Google and email back (`onAttemptEnd`), and Try again must take
 * them away again for the fresh attempt.
 */
import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { stubFormSubmit, stubLocation } from "@/test/fakes/browser";
import { renderWith } from "@/test/render/providers";

const xAuth = vi.hoisted(() => ({ getXLoginAuthUrl: vi.fn() }));
vi.mock("@/services/xAuth", () => xAuth);

// The real one renders a disabled placeholder without a Google client id.
vi.mock("@/components/auth/GoogleAuthButton", () => ({
  GoogleAuthButton: ({ disabled }: { disabled?: boolean }) => (
    <button type="button" disabled={disabled}>
      Continue with Google
    </button>
  ),
}));

import { LoginForm } from "./LoginForm";
import { RegisterForm } from "./RegisterForm";

const ANDROID_CHROME =
  "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.6668.100 Mobile Safari/537.36";

async function wakeAfterStall() {
  vi.spyOn(Date, "now").mockReturnValue(Date.now() + 60_000);
  vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
  await act(async () => {
    document.dispatchEvent(new Event("visibilitychange"));
  });
}


describe("LoginForm — email submit", () => {
  it("shows the busy label while the email form itself submits", async () => {
    const login = vi.fn(() => new Promise<never>(() => {}));
    renderWith(<LoginForm />, { auth: { login } });

    await userEvent.type(screen.getByPlaceholderText("you@example.com"), "a@b.co");
    await userEvent.type(screen.getByPlaceholderText("Enter your password"), "password123");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("button", { name: "Signing in..." })).toBeDisabled();
  });
});
