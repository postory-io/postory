import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { XConnectedElsewhereBanner } from "@/components/auth/XConnectedElsewhereBanner";
import { renderWithProviders } from "@/test/render";

describe("XConnectedElsewhereBanner", () => {
  it("names Google and the masked address", () => {
    renderWithProviders(
      <XConnectedElsewhereBanner
        hint={{ method: "google", email_masked: "v•••@gmail.com" }}
      />,
    );
    expect(screen.getByTestId("x-connected-elsewhere")).toHaveTextContent(
      /^This X account is connected to a Postory account that signs in with Google \(v•••@gmail\.com\)\. Sign in with Google to use it\.$/,
    );
  });

  it("names email and password for an email account", () => {
    renderWithProviders(
      <XConnectedElsewhereBanner
        hint={{ method: "email", email_masked: "a•••@corp.io" }}
      />,
    );
    expect(screen.getByTestId("x-connected-elsewhere")).toHaveTextContent(
      /^This X account is connected to a Postory account that signs in with email \(a•••@corp\.io\)\. Sign in with your email and password\.$/,
    );
  });

  it("shows plain copy for the connect path's same-X-account method", () => {
    // X sign-in never refuses with it; only a crafted /login link carries it.
    renderWithProviders(
      <XConnectedElsewhereBanner
        hint={{ method: "x_same", email_masked: "v•••@gmail.com" }}
      />,
    );
    expect(screen.getByTestId("x-connected-elsewhere")).toHaveTextContent(
      /^This X account is connected to another Postory account\. Sign in to that account to use it\.$/,
    );
  });

  it("falls back to plain copy without a hint", () => {
    renderWithProviders(<XConnectedElsewhereBanner hint={null} />);
    expect(screen.getByTestId("x-connected-elsewhere")).toHaveTextContent(
      /^This X account is connected to another Postory account\. Sign in to that account to use it\.$/,
    );
  });
});
