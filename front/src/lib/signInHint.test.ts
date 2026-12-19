import { describe, expect, it } from "vitest";

import {
  connectedElsewhereLoginPath,
  parseSignInHint,
  readConnectedElsewhere,
} from "@/lib/signInHint";

describe("sign-in hint", () => {
  it("round-trips the backend's hint through the /login query", () => {
    const path = connectedElsewhereLoginPath({
      method: "google",
      email_masked: "v•••@gmail.com",
    });
    const params = new URL(path, "https://postory.io").searchParams;

    expect(new URL(path, "https://postory.io").pathname).toBe("/login");
    expect(readConnectedElsewhere(params)).toEqual({
      hint: { method: "google", email_masked: "v•••@gmail.com" },
    });
  });

  it("keeps add-account mode on the way back", () => {
    expect(connectedElsewhereLoginPath(null, true)).toBe(
      "/login?error=x_connected_elsewhere&addAccount=1",
    );
  });

  it("refuses text that is not a masked address, and unknown methods", () => {
    expect(
      parseSignInHint({ method: "email", email_masked: "Call +1 800 555 0100 now" }),
    ).toEqual({ method: "email", email_masked: null });
    expect(parseSignInHint({ method: "phone", email_masked: null })).toBeNull();
    expect(parseSignInHint(null)).toBeNull();
  });

  it("accepts the connect path's same-X-account method", () => {
    expect(parseSignInHint({ method: "x_same", email_masked: "v•••@gmail.com" })).toEqual({
      method: "x_same",
      email_masked: "v•••@gmail.com",
    });
    expect(parseSignInHint({ method: "x", email_masked: "v•••@gmail.com" })).toEqual({
      method: "x",
      email_masked: "v•••@gmail.com",
    });
    const path = connectedElsewhereLoginPath({ method: "x_same", email_masked: null });
    expect(readConnectedElsewhere(new URL(path, "https://postory.io").searchParams)).toEqual({
      hint: { method: "x_same", email_masked: null },
    });
  });

  it("reads nothing without the error code", () => {
    expect(readConnectedElsewhere(new URLSearchParams("method=google"))).toBeNull();
  });
});
