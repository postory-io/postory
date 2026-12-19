/**
 * /register and /login tell a person inside an app's built-in browser that
 * Google and X sign-in cannot finish there, and give the page's link to open
 * in Safari or Chrome (a Gemini-app WKWebView visitor tried X 3
 * times and Google 4 times and never got in). A real browser sees nothing.
 */
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { renderWith } from "@/test/render/providers";

import { InAppSignInNote, useInAppSignIn } from "./InAppSignInNote";

/** The note with a stand-in for the form's X button. */
function Page({
  surface,
  onGo = () => {},
  onGoogle = () => {},
}: {
  surface: "register" | "login";
  onGo?: () => void;
  onGoogle?: () => void;
}) {
  const signIn = useInAppSignIn(surface);
  return (
    <>
      <InAppSignInNote surface={surface} signIn={signIn} />
      <button onClick={() => !signIn.hold("X") && onGo()}>X</button>
      <button onClick={() => !signIn.hold("Google") && onGoogle()}>Google</button>
    </>
  );
}

const GEMINI_IOS =
  "Mozilla/5.0 (iPhone; CPU iPhone OS 26_6_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 GoogleWv/1.0 (WKWebView) GeminiiOS/1.2026.4870302";
const SAFARI_IOS =
  "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.7 Mobile/15E148 Safari/604.1";

const GOOGLE_APP_IOS =
  "Mozilla/5.0 (iPhone; CPU iPhone OS 27_2_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) GSA/449.2.1027427929 Mobile/15E148 Safari/604.1";
const CHROME_MAC =
  "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36";

function asBrowser(ua: string) {
  vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(ua);
}

afterEach(() => vi.restoreAllMocks());

describe("InAppSignInNote", () => {
  it("names Safari and email inside the Gemini app's browser, and copies the page link", async () => {
    asBrowser(GEMINI_IOS);
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    renderWith(<Page surface="register" />);

    const note = await screen.findByTestId("inapp-signin-note");
    expect(note).toHaveTextContent("Open this page in Safari");
    expect(note).toHaveTextContent("or sign up with email below");

    await userEvent.click(screen.getByTestId("inapp-signin-copy"));
    expect(writeText).toHaveBeenCalledWith(window.location.href);
    expect(await screen.findByText("Link copied")).toBeInTheDocument();
  });

  it("shows the link to copy by hand when the clipboard is blocked", async () => {
    asBrowser(GEMINI_IOS);
    Object.defineProperty(navigator, "clipboard", { value: undefined, configurable: true });
    renderWith(<Page surface="login" />);

    expect(await screen.findByTestId("inapp-signin-note")).toHaveTextContent("or sign in with email below");
    await userEvent.click(screen.getByTestId("inapp-signin-copy"));
    expect(await screen.findByTestId("inapp-signin-link")).toHaveValue(window.location.href);
  });

  it("stops a tap on X, copies the link instead, and lets it through on ask", async () => {
    // The second Gemini visitor saw the note, tapped X anyway and was lost, twice.
    asBrowser(GEMINI_IOS);
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    const onGo = vi.fn();
    renderWith(<Page surface="register" onGo={onGo} />);
    await screen.findByTestId("inapp-signin-note");

    await userEvent.click(screen.getByRole("button", { name: "X" }));
    expect(onGo).not.toHaveBeenCalled();
    expect(writeText).toHaveBeenCalledWith(window.location.href);
    await waitFor(() =>
      expect(screen.getByTestId("inapp-signin-note")).toHaveTextContent("so we copied this page’s link. Open Safari"),
    );

    await userEvent.click(screen.getByTestId("inapp-signin-try-here"));
    await userEvent.click(screen.getByRole("button", { name: "X" }));
    expect(onGo).toHaveBeenCalledOnce();
  });

  it("in the Google app on iPhone holds only the X tap: Google sign-in works there", async () => {
    // 3 of 13 who tapped X in Google's iPhone app since 09-01 reached our callback.
    asBrowser(GOOGLE_APP_IOS);
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    const onGo = vi.fn();
    const onGoogle = vi.fn();
    renderWith(<Page surface="register" onGo={onGo} onGoogle={onGoogle} />);
    await waitFor(() => expect(screen.queryByTestId("inapp-signin-note")).toBeNull());

    await userEvent.click(screen.getByRole("button", { name: "Google" }));
    expect(onGoogle).toHaveBeenCalledOnce();
    expect(screen.queryByTestId("inapp-signin-note")).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "X" }));
    expect(onGo).not.toHaveBeenCalled();
    await waitFor(() =>
      expect(screen.getByTestId("inapp-signin-note")).toHaveTextContent("X can’t finish signing you in here"),
    );
    await userEvent.click(screen.getByTestId("inapp-signin-try-here"));
    await userEvent.click(screen.getByRole("button", { name: "X" }));
    expect(onGo).toHaveBeenCalledOnce();
  });

  it.each([
    ["a computer's browser that came from an X post", CHROME_MAC, "https://t.co/abc"],
  ])("leaves %s alone", async (_name, ua, referrer) => {
    asBrowser(ua);
    vi.spyOn(document, "referrer", "get").mockReturnValue(referrer);
    const onGo = vi.fn();
    renderWith(<Page surface="register" onGo={onGo} />);
    await userEvent.click(screen.getByRole("button", { name: "X" }));
    expect(onGo).toHaveBeenCalledOnce();
    expect(screen.queryByTestId("inapp-signin-note")).toBeNull();
  });

  it("stays hidden in Safari itself", async () => {
    asBrowser(SAFARI_IOS);
    renderWith(<Page surface="register" />);
    await waitFor(() => expect(screen.queryByTestId("inapp-signin-note")).toBeNull());
  });
});
