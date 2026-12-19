import { createIntl } from "react-intl";
import { describe, expect, it } from "vitest";

import en from "@/locales/en.json";
import { ApiError } from "@/services/api";

import { authErrorMessage } from "./authErrorMessage";

const intl = createIntl({ locale: "en", messages: en });

describe("authErrorMessage", () => {
  it("a 429 is the catalogue line, never the back's English", () => {
    const err = new ApiError(429, "Rate limit exceeded (10 per 1 minute). Please wait and try again.");
    expect(authErrorMessage(intl, err, "fallback")).toBe(en["auth.error.rate_limited"]);
  });

  it("a 401 is invalid credentials on a sign-in only", () => {
    const err = new ApiError(401, "Invalid email or password");
    expect(authErrorMessage(intl, err, "fallback", { credentials: true })).toBe(en["auth.error.invalid_credentials"]);
    expect(authErrorMessage(intl, err, "fallback")).toBe("Invalid email or password");
  });

  it("a token request's 4xx is the caller's invalid-link line; a 5xx is not", () => {
    const opts = { invalidToken: "link-line" };
    for (const status of [400, 404, 410, 422]) {
      expect(authErrorMessage(intl, new ApiError(status, "Invalid or expired verification token"), "fb", opts)).toBe(
        "link-line",
      );
    }
    expect(authErrorMessage(intl, new ApiError(429, "Rate limit exceeded"), "fb", opts)).toBe(
      en["auth.error.rate_limited"],
    );
    expect(authErrorMessage(intl, new ApiError(500, "Internal Server Error"), "fb", opts)).toBe(
      "Internal Server Error",
    );
  });

  it("register's taken-email 400 reads by its code", () => {
    const taken = new ApiError(400, "Email already registered", {
      body: { detail: "Email already registered", code: "email_taken" },
    });
    expect(authErrorMessage(intl, taken, "fb")).toBe(en["auth.error.email_taken"]);
    // The words alone decide nothing: an uncoded 400 keeps its detail.
    expect(authErrorMessage(intl, new ApiError(400, "Email already registered"), "fb")).toBe(
      "Email already registered",
    );
  });

  it("another ApiError keeps its detail; anything else is the fallback", () => {
    expect(authErrorMessage(intl, new ApiError(409, "Handle already linked"), "fb")).toBe("Handle already linked");
    expect(authErrorMessage(intl, new Error("boom"), "fb")).toBe("fb");
  });
});
