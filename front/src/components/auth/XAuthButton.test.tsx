/**
 * "Continue with X" opens the connect funnel only on /register. A returning
 * user's login onto a healthy connection sends no `social_account_connected`,
 * so a start fired from /login reads as a stall in the funnel and in
 * prod-watch's stuck-funnel check.
 *
 * On Android it launches through a GET form submit X's app cannot claim,
 * and a launch that leaves the page standing is a stall:
 * the app-opened panel there, and `onAttemptEnd` re-arms Google and email.
 */
import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import analytics from "@/lib/analytics";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ANDROID_FORM_LAUNCH_FLAG } from "@/lib/oauthLaunch";
import { clearSameTabLaunch, markSameTabLaunch } from "@/services/connectors";
import { stubFormSubmit, stubLocation } from "@/test/fakes/browser";
import { renderWith } from "@/test/render/providers";

const xAuth = vi.hoisted(() => ({ getXLoginAuthUrl: vi.fn() }));
vi.mock("@/services/xAuth", () => xAuth);

import { XAuthButton } from "./XAuthButton";

const AUTH_URL = "https://x.com/i/oauth2/authorize?state=s";

beforeEach(() => {
  xAuth.getXLoginAuthUrl.mockResolvedValue({ auth_url: AUTH_URL });
});

describe("XAuthButton — connect funnel", () => {
  it("on /register, opens the funnel with entry_point x_signup", async () => {
    const location = stubLocation();
    renderWith(<XAuthButton mode="signup" />, { auth: true });

    await userEvent.click(screen.getByTestId("x-auth-button"));

    await waitFor(() => expect(location.assign).toHaveBeenCalledWith(AUTH_URL));
    expect(analytics.capture).toHaveBeenCalledExactlyOnceWith("oauth_connect_started", {
      platform: "x",
      entry_point: "x_signup",
      launch: "direct",
    });
  });

  it("on /login, fires no connect event at all", async () => {
    const location = stubLocation();
    renderWith(<XAuthButton mode="login" />, { auth: true });

    await userEvent.click(screen.getByTestId("x-auth-button"));

    await waitFor(() => expect(location.assign).toHaveBeenCalledWith(AUTH_URL));
    expect(analytics.capture).not.toHaveBeenCalled();
  });

  it.each(["signup", "login"] as const)(
    "sends mode=%s so the server labels the attempt's flow",
    async (mode) => {
      const location = stubLocation();
      renderWith(<XAuthButton mode={mode} />, { auth: true });

      await userEvent.click(screen.getByTestId("x-auth-button"));

      await waitFor(() => expect(location.assign).toHaveBeenCalledWith(AUTH_URL));
      expect(xAuth.getXLoginAuthUrl).toHaveBeenLastCalledWith(
        expect.objectContaining({ mode }),
      );
    },
  );
  it("flag unset sends no scopes (today's write-scope sign-in)", async () => {
    const location = stubLocation();
    renderWith(<XAuthButton mode="signup" />, { auth: true });

    await userEvent.click(screen.getByTestId("x-auth-button"));

    await waitFor(() => expect(location.assign).toHaveBeenCalledWith(AUTH_URL));
    expect(xAuth.getXLoginAuthUrl.mock.lastCall?.[0]).not.toHaveProperty("scopes");
  });

  it("flag x-signin-read-scopes on sends scopes=read", async () => {
    vi.mocked(analytics.isFeatureEnabled).mockImplementation(
      (key: string) => key === "x-signin-read-scopes",
    );
    const location = stubLocation();
    renderWith(<XAuthButton mode="signup" />, { auth: true });

    await userEvent.click(screen.getByTestId("x-auth-button"));

    await waitFor(() => expect(location.assign).toHaveBeenCalledWith(AUTH_URL));
    expect(xAuth.getXLoginAuthUrl).toHaveBeenLastCalledWith(
      expect.objectContaining({ scopes: "read" }),
    );
    vi.mocked(analytics.isFeatureEnabled).mockReset();
  });

  it("flag on, /login still asks the write scopes (a read sign-in revokes the user's channel grant)", async () => {
    vi.mocked(analytics.isFeatureEnabled).mockImplementation(
      (key: string) => key === "x-signin-read-scopes",
    );
    const location = stubLocation();
    renderWith(<XAuthButton mode="login" />, { auth: true });

    await userEvent.click(screen.getByTestId("x-auth-button"));

    await waitFor(() => expect(location.assign).toHaveBeenCalledWith(AUTH_URL));
    expect(xAuth.getXLoginAuthUrl.mock.lastCall?.[0]).not.toHaveProperty("scopes");
    vi.mocked(analytics.isFeatureEnabled).mockReset();
  });
});

const ANDROID_CHROME =
  "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.6668.100 Mobile Safari/537.36";
const DESKTOP_CHROME =
  "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36";

/** Wake this tab as if a minute had passed: past the stall deadline. */
async function wakeAfterStall() {
  vi.spyOn(Date, "now").mockReturnValue(Date.now() + 60_000);
  vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
  await act(async () => {
    document.dispatchEvent(new Event("visibilitychange"));
  });
}

describe("XAuthButton — Android form launch", () => {
  it("on Android submits a GET form to X's authorize page; launch: form", async () => {
    const location = stubLocation();
    const { submitted } = stubFormSubmit();
    vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(ANDROID_CHROME);
    renderWith(<XAuthButton mode="signup" />, { auth: true });

    await userEvent.click(screen.getByTestId("x-auth-button"));

    await waitFor(() => expect(submitted).toHaveLength(1));
    expect(submitted[0]).toMatchObject({
      method: "get",
      action: "https://x.com/i/oauth2/authorize",
      fields: [["state", "s"]],
    });
    expect(location.assign).not.toHaveBeenCalled();
    expect(analytics.capture).toHaveBeenCalledExactlyOnceWith("oauth_connect_started", {
      platform: "x",
      entry_point: "x_signup",
      launch: "form",
    });
  });

  it("on Android with the flag explicitly off, assigns as before; launch: direct", async () => {
    vi.mocked(analytics.isFeatureEnabled).mockImplementation((key: string) =>
      key === ANDROID_FORM_LAUNCH_FLAG ? false : undefined,
    );
    const location = stubLocation();
    const { submitted } = stubFormSubmit();
    vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(ANDROID_CHROME);
    renderWith(<XAuthButton mode="signup" />, { auth: true });

    await userEvent.click(screen.getByTestId("x-auth-button"));

    await waitFor(() => expect(location.assign).toHaveBeenCalledWith(AUTH_URL));
    expect(submitted).toHaveLength(0);
    expect(analytics.capture).toHaveBeenCalledWith(
      "oauth_connect_started",
      expect.objectContaining({ launch: "direct" }),
    );
  });

  it("on desktop assigns and never builds a form", async () => {
    const location = stubLocation();
    const { submitted } = stubFormSubmit();
    vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(DESKTOP_CHROME);
    renderWith(<XAuthButton mode="signup" />, { auth: true });

    await userEvent.click(screen.getByTestId("x-auth-button"));

    await waitFor(() => expect(location.assign).toHaveBeenCalledWith(AUTH_URL));
    expect(submitted).toHaveLength(0);
  });
});

describe("XAuthButton — a launch that never left", () => {
  it("on Android: the app-opened panel, the stall event, onAttemptEnd; Try again is a fresh attempt", async () => {
    stubLocation();
    const { submitted } = stubFormSubmit();
    vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(ANDROID_CHROME);
    const onAttemptEnd = vi.fn();
    renderWith(<XAuthButton mode="signup" onAttemptEnd={onAttemptEnd} />, { auth: true });
    await userEvent.click(screen.getByTestId("x-auth-button"));
    await waitFor(() => expect(submitted).toHaveLength(1));
    expect(screen.getByTestId("x-auth-button")).toBeDisabled();
    expect(screen.queryByTestId("x-auth-stalled")).toBeNull();

    await wakeAfterStall();

    const panel = screen.getByTestId("x-auth-stalled");
    expect(panel).toHaveTextContent("X opened its app instead of the sign-in page");
    expect(panel).toHaveTextContent(
      "Keeps opening the X app? On your phone: Settings → Apps → X → Open by default → turn off “Open supported links”, then press Try again.",
    );
    expect(screen.getByTestId("x-auth-stall-fallback")).toHaveTextContent(
      /^Or sign up with Google or email below — you can connect X later\.$/,
    );
    expect(onAttemptEnd).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("x-auth-button")).toBeEnabled();
    expect(analytics.capture).toHaveBeenCalledWith("oauth_connect_stalled", {
      platform: "x",
      entry_point: "x_signup",
      reason: "navigation_never_left",
      elapsed_ms: expect.any(Number),
      launch: "form",
    });

    vi.mocked(Date.now).mockRestore();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));

    await waitFor(() => expect(submitted).toHaveLength(2));
    expect(xAuth.getXLoginAuthUrl).toHaveBeenCalledTimes(2);
    expect(screen.queryByTestId("x-auth-stalled")).toBeNull();
    expect(analytics.capture).toHaveBeenCalledWith(
      "oauth_connect_recovery",
      expect.objectContaining({ platform: "x", entry_point: "x_signup", action: "try_again_app_opened" }),
    );
  });

  it("on /login the stall reports entry_point x_login and points to Google or email sign-in", async () => {
    stubLocation();
    stubFormSubmit();
    vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(ANDROID_CHROME);
    renderWith(<XAuthButton mode="login" />, { auth: true });
    await userEvent.click(screen.getByTestId("x-auth-button"));
    await waitFor(() => expect(xAuth.getXLoginAuthUrl).toHaveBeenCalled());

    await wakeAfterStall();

    expect(screen.getByTestId("x-auth-stall-fallback")).toHaveTextContent(
      /^Or sign in with Google or email below\.$/,
    );
    expect(analytics.capture).toHaveBeenCalledWith(
      "oauth_connect_stalled",
      expect.objectContaining({ entry_point: "x_login", launch: "form" }),
    );
  });

  it("off Android: no panel, the spinner clears and onAttemptEnd fires", async () => {
    const location = stubLocation();
    vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(DESKTOP_CHROME);
    const onAttemptEnd = vi.fn();
    renderWith(<XAuthButton mode="signup" onAttemptEnd={onAttemptEnd} />, { auth: true });
    await userEvent.click(screen.getByTestId("x-auth-button"));
    await waitFor(() => expect(location.assign).toHaveBeenCalled());

    await wakeAfterStall();

    expect(screen.queryByTestId("x-auth-stalled")).toBeNull();
    expect(onAttemptEnd).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("x-auth-button")).toBeEnabled();
    expect(analytics.capture).toHaveBeenCalledWith(
      "oauth_connect_stalled",
      expect.objectContaining({ launch: "direct" }),
    );
  });


  // The bfcache freezes the clock on X; the restore's visibilitychange runs
  // before the pageshow reset, so that wake must read as a return.

  // X → callback (it drops the marker) → /welcome → /app → Back.
  it("a Back after a finished sign-in (the callback took the marker): no stall, no panel, the attempt ends", async () => {
    stubLocation();
    const { submitted } = stubFormSubmit();
    vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(ANDROID_CHROME);
    const onAttemptEnd = vi.fn();
    renderWith(<XAuthButton mode="signup" onAttemptEnd={onAttemptEnd} />, { auth: true });
    await userEvent.click(screen.getByTestId("x-auth-button"));
    await waitFor(() => expect(submitted).toHaveLength(1));
    expect(sessionStorage.getItem(MARKER)).not.toBeNull();

    act(() => {
      window.dispatchEvent(new Event("pagehide"));
    });
    clearSameTabLaunch(); // as /auth/x/callback does on arrival
    vi.spyOn(Date, "now").mockReturnValue(Date.now() + 60_000);
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await pageshow();

    expect(stalledCalls()).toHaveLength(0);
    expect(analytics.capture).not.toHaveBeenCalledWith("oauth_connect_help_shown", expect.anything());
    expect(screen.queryByTestId("x-auth-returned")).toBeNull();
    expect(screen.queryByTestId("x-auth-stalled")).toBeNull();
    expect(onAttemptEnd).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("x-auth-button")).toBeEnabled();
  });

  it("no sessionStorage (the marker never landed): a Back still reports one returned_without_result", async () => {
    stubLocation();
    const { submitted } = stubFormSubmit();
    vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(ANDROID_CHROME);
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("blocked", "SecurityError");
    });
    const onAttemptEnd = vi.fn();
    renderWith(<XAuthButton mode="signup" onAttemptEnd={onAttemptEnd} />, { auth: true });
    await userEvent.click(screen.getByTestId("x-auth-button"));
    await waitFor(() => expect(submitted).toHaveLength(1));
    expect(sessionStorage.getItem(MARKER)).toBeNull();

    act(() => {
      window.dispatchEvent(new Event("pagehide"));
    });
    vi.spyOn(Date, "now").mockReturnValue(Date.now() + 60_000);
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });

    expect(stalledCalls()).toEqual([["oauth_connect_stalled", returnedEvent("x_signup", "form")]]);
    expect(screen.queryByTestId("x-auth-stalled")).toBeNull();
    expect(onAttemptEnd).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("x-auth-button")).toBeEnabled();
  });

  it("a never-left stall drops the marker: a later Back reports nothing more", async () => {
    stubLocation();
    stubFormSubmit();
    vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(ANDROID_CHROME);
    renderWith(<XAuthButton mode="signup" />, { auth: true });
    await userEvent.click(screen.getByTestId("x-auth-button"));
    await waitFor(() => expect(sessionStorage.getItem(MARKER)).not.toBeNull());

    await wakeAfterStall();
    expect(sessionStorage.getItem(MARKER)).toBeNull();
    await act(async () => {
      window.dispatchEvent(new Event("pageshow"));
    });

    expect(stalledCalls()).toEqual([
      ["oauth_connect_stalled", expect.objectContaining({ reason: "navigation_never_left" })],
    ]);
    expect(screen.queryByTestId("x-auth-returned")).toBeNull();
  });

  it("a start that fails ends the attempt too, and leaves no marker", async () => {
    stubLocation();
    vi.spyOn(console, "error").mockImplementation(() => {});
    xAuth.getXLoginAuthUrl.mockRejectedValueOnce(new Error("502"));
    const onAttemptEnd = vi.fn();
    renderWith(<XAuthButton mode="signup" onAttemptEnd={onAttemptEnd} />, { auth: true });

    await userEvent.click(screen.getByTestId("x-auth-button"));

    await waitFor(() => expect(onAttemptEnd).toHaveBeenCalledTimes(1));
    expect(screen.getByTestId("x-auth-button")).toBeEnabled();
    expect(sessionStorage.getItem(MARKER)).toBeNull();
  });
});

const MARKER = "postory_oauth_same_tab_launch";

const stalledCalls = () =>
  vi.mocked(analytics.capture).mock.calls.filter(([event]) => event === "oauth_connect_stalled");

const returnedEvent = (entryPoint: string, launch: string) => ({
  platform: "x",
  entry_point: entryPoint,
  reason: "returned_without_result",
  elapsed_ms: expect.any(Number),
  launch,
});

/** A launch made `agoMs` ago from `entryPoint`, as `markSameTabLaunch` writes it. */
const storeMarker = (entryPoint: string | undefined, agoMs: number, launch = "direct") => {
  vi.spyOn(Date, "now").mockReturnValueOnce(Date.now() - agoMs);
  markSameTabLaunch("x", launch, entryPoint);
};

const pageshow = async () => {
  await act(async () => {
    window.dispatchEvent(new Event("pageshow"));
  });
};

/** Desktop "Continue with X": the same-tab launch, the page "leaves" (location stubbed). */
const launchDesktop = async (mode: "signup" | "login") => {
  const location = stubLocation();
  vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(DESKTOP_CHROME);
  const onAttemptEnd = vi.fn();
  renderWith(<XAuthButton mode={mode} onAttemptEnd={onAttemptEnd} />, { auth: true });
  await userEvent.click(screen.getByTestId("x-auth-button"));
  await waitFor(() => expect(location.assign).toHaveBeenCalledTimes(1));
  return { location, onAttemptEnd };
};

describe("XAuthButton — Back from X without signing in", () => {
  it("the launch leaves a marker with its entry point", async () => {
    await launchDesktop("signup");

    expect(JSON.parse(sessionStorage.getItem(MARKER) ?? "null")).toEqual({
      platform: "x",
      launch: "direct",
      startedAt: expect.any(Number),
      entryPoint: "x_signup",
    });
  });



  it("signed in since the launch: the sign-in finished, so no stall and no panel", async () => {
    storeMarker("x_signup", 50_000);
    localStorage.setItem("auth_token", "t");

    renderWith(<XAuthButton mode="signup" />, { auth: true });
    await pageshow();

    expect(stalledCalls()).toHaveLength(0);
    expect(screen.queryByTestId("x-auth-returned")).toBeNull();
    expect(sessionStorage.getItem(MARKER)).toBeNull();
    localStorage.removeItem("auth_token");
  });

  it("past 30 min the marker is a forgotten attempt: dropped, nothing sent", async () => {
    storeMarker("x_signup", 31 * 60_000);

    renderWith(<XAuthButton mode="signup" />, { auth: true });

    await act(async () => {});
    expect(stalledCalls()).toHaveLength(0);
    expect(screen.queryByTestId("x-auth-returned")).toBeNull();
    expect(sessionStorage.getItem(MARKER)).toBeNull();
  });

  it("leaves /welcome's marker for /welcome", async () => {
    storeMarker(undefined, 6_000);

    renderWith(<XAuthButton mode="signup" />, { auth: true });

    await act(async () => {});
    expect(stalledCalls()).toHaveLength(0);
    expect(sessionStorage.getItem(MARKER)).not.toBeNull();
  });

  it("Sign in to X first opens X's login in a new tab; Try again is a fresh attempt", async () => {
    const opened = vi.spyOn(window, "open").mockReturnValue(null);
    const { location } = await launchDesktop("signup");
    await pageshow();

    await userEvent.click(screen.getByRole("button", { name: "Sign in to X first" }));
    expect(opened).toHaveBeenCalledWith("https://x.com/login", "_blank", "noopener,noreferrer");
    expect(analytics.capture).toHaveBeenCalledWith("oauth_connect_recovery", {
      platform: "x",
      entry_point: "x_signup",
      action: "provider_login",
      variant: "default",
    });

    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(location.assign).toHaveBeenCalledTimes(2));
    expect(screen.queryByTestId("x-auth-returned")).toBeNull();
    expect(sessionStorage.getItem(MARKER)).not.toBeNull();
    expect(analytics.capture).toHaveBeenCalledWith(
      "oauth_connect_recovery",
      expect.objectContaining({ action: "try_again", entry_point: "x_signup" }),
    );
  });

});
