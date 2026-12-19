/**
 * "Continue with Google" on Android goes by full-page redirect, never the GIS
 * popup: there the popup reports `popup_closed` ~3 s after the click and the
 * user lands on / signed out. Kill switch:
 * `google-android-redirect` — only an explicit `false` brings the popup back.
 */
import { act, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import analytics from "@/lib/analytics";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { stubLocation } from "@/test/fakes/browser";
import { renderWith } from "@/test/render/providers";

const gis = vi.hoisted(() => ({
  login: vi.fn(),
  loaded: true,
  options: null as null | { onSuccess: (t: { access_token: string }) => Promise<void> },
}));
vi.mock("@react-oauth/google", () => ({
  GoogleOAuthProvider: ({ children }: { children: React.ReactNode }) => children,
  useGoogleLogin: (options: typeof gis.options) => {
    gis.options = options;
    return gis.login;
  },
  useGoogleOAuth: () => ({ clientId: "cid", scriptLoadedSuccessfully: gis.loaded }),
}));

const redirect = vi.hoisted(() => ({ start: vi.fn() }));
vi.mock("@/lib/googleRedirect", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/googleRedirect")>();
  return {
    ...actual,
    startGoogleRedirect: (...args: Parameters<typeof actual.startGoogleRedirect>) => {
      redirect.start(...args);
      actual.startGoogleRedirect(...args);
    },
  };
});

import { GOOGLE_ANDROID_REDIRECT_FLAG } from "@/lib/googleRedirect";
import { GoogleAuthButtonInner } from "./GoogleAuthButtonInner";

const ANDROID_CHROME =
  "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Mobile Safari/537.36";
const DESKTOP_CHROME =
  "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36";

function useUa(ua: string) {
  vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(ua);
}

async function clickGoogle(props: { onError?: (e: string) => void } = {}) {
  renderWith(<GoogleAuthButtonInner clientId="cid" next="/following" source="hook-generator" {...props} />, {
    auth: true,
  });
  await userEvent.click(screen.getByRole("button", { name: /continue with google/i }));
}

beforeEach(() => {
  gis.login.mockReset();
  redirect.start.mockReset();
  vi.mocked(analytics.isFeatureEnabled).mockReset();
  gis.loaded = true;
});
afterEach(() => vi.restoreAllMocks());

describe("GoogleAuthButtonInner — Android redirect", () => {
  it("on Android: redirects to Google with the callback, captures detail android, no popup", async () => {
    useUa(ANDROID_CHROME);
    const location = stubLocation("https://postory.io/register?next=/following");

    await clickGoogle();

    expect(gis.login).not.toHaveBeenCalled();
    expect(redirect.start).toHaveBeenCalledExactlyOnceWith("cid", "/following", {
      addAccount: false,
      source: "hook-generator",
    });
    expect(analytics.capture).toHaveBeenCalledWith("google_login_redirect_fallback", {
      detail: "android",
    });
    const url = new URL(location.assign.mock.calls[0][0]);
    expect(`${url.origin}${url.pathname}`).toBe("https://accounts.google.com/o/oauth2/v2/auth");
    expect(url.searchParams.get("redirect_uri")).toBe("https://postory.io/auth/google/callback");
    expect(url.searchParams.get("client_id")).toBe("cid");
    // The callback reads `next` and `state` back from this stash.
    const stash = JSON.parse(sessionStorage.getItem("postory_google_redirect")!);
    expect(stash).toMatchObject({ next: "/following", source: "hook-generator", state: url.searchParams.get("state") });
    // Not add-account mode: no snapshot, so the callback runs no cap check.
    expect(sessionStorage.getItem("postory_add_account_redirect")).toBeNull();
  });

  it("flag explicitly false: the popup, as before", async () => {
    useUa(ANDROID_CHROME);
    vi.mocked(analytics.isFeatureEnabled).mockImplementation(
      (key: string) => (key === GOOGLE_ANDROID_REDIRECT_FLAG ? false : undefined) as boolean,
    );
    stubLocation();

    await clickGoogle();

    expect(gis.login).toHaveBeenCalledTimes(1);
    expect(redirect.start).not.toHaveBeenCalled();
  });

  it("the popup's exchange carries the page's ?ref, so the new account is credited to it", async () => {
    useUa(DESKTOP_CHROME);
    stubLocation();
    const loginWithGoogle = vi.fn().mockResolvedValue({ access_token: "t", token_type: "bearer" });
    renderWith(<GoogleAuthButtonInner clientId="cid" source="hook-generator" />, {
      auth: { loginWithGoogle },
    });
    await act(() => gis.options!.onSuccess({ access_token: "tok" }));
    expect(loginWithGoogle).toHaveBeenCalledWith(
      expect.objectContaining({ token: "tok", source: "hook-generator" }),
    );
  });

  it("off Android: the popup", async () => {
    useUa(DESKTOP_CHROME);
    stubLocation();

    await clickGoogle();

    expect(gis.login).toHaveBeenCalledTimes(1);
    expect(redirect.start).not.toHaveBeenCalled();
    expect(analytics.capture).not.toHaveBeenCalledWith(
      "google_login_redirect_fallback",
      expect.anything(),
    );
  });

  it("clicked before Google's script loaded: the redirect, never a click that does nothing", async () => {
    useUa(DESKTOP_CHROME);
    stubLocation("https://postory.io/login");
    gis.loaded = false;

    await clickGoogle();

    expect(gis.login).not.toHaveBeenCalled();
    expect(redirect.start).toHaveBeenCalledTimes(1);
    expect(analytics.capture).toHaveBeenCalledWith("google_login_redirect_fallback", { detail: "script_not_loaded" });
  });

  it("back from Google (bfcache restore) ends the attempt so the form works again", async () => {
    useUa(ANDROID_CHROME);
    stubLocation();
    const onError = vi.fn();

    await clickGoogle({ onError });
    expect(onError).not.toHaveBeenCalled();
    act(() => {
      window.dispatchEvent(new Event("pageshow"));
    });

    expect(onError).toHaveBeenCalledExactlyOnceWith("Google sign-in was cancelled.");
  });
});
