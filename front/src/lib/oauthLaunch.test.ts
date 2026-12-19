/**
 * `launchUrl` decides whether a connect leaves through a Chrome intent (so the
 * X / Threads Android app cannot claim the authorize page) or goes direct. A
 * wrong "yes" moves the flow into Chrome from another browser, where the user
 * has no Postory session; a wrong "no" is the 0-of-5 phone week it exists for.
 *
 * `planLaunch` puts the X form launch first on Android: a
 * GET form submit X's app cannot claim. Off Android it must stay exactly
 * `launchUrl` — desktop and iOS never read its flag.
 */
import analytics from "@/lib/analytics";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  ANDROID_CHROME_INTENT_FLAG,
  ANDROID_FORM_LAUNCH_FLAG,
  chromeIntentUrl,
  isAndroidChrome,
  launchKind,
  launchUrl,
  launchesForm,
  planLaunch,
  runLaunch,
  submitAuthorizeForm,
} from "@/lib/oauthLaunch";
import { isNavigatingAwayNow } from "@/services/apiRetry";
import { stubFormSubmit, stubLocation } from "@/test/fakes/browser";

const UA = {
  androidChrome:
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.6668.100 Mobile Safari/537.36",
  androidWebView:
    "Mozilla/5.0 (Linux; Android 14; Pixel 8 Build/AP2A; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/129.0.6668.100 Mobile Safari/537.36",
  samsung:
    "Mozilla/5.0 (Linux; Android 14; SM-S921B) AppleWebKit/537.36 (KHTML, like Gecko) SamsungBrowser/25.0 Chrome/121.0.0.0 Mobile Safari/537.36",
  firefoxAndroid: "Mozilla/5.0 (Android 14; Mobile; rv:130.0) Gecko/130.0 Firefox/130.0",
  iosSafari:
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.6 Mobile/15E148 Safari/604.1",
  desktopChrome:
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
  xInAppAndroid:
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Mobile Safari/537.36 TwitterAndroid",
};

const X_AUTH =
  "https://x.com/i/oauth2/authorize?response_type=code&client_id=c&state=s1&code_challenge=cc";
const THREADS_AUTH =
  "https://www.threads.com/oauth/authorize?client_id=1&scope=threads_basic&state=s2#weblink";

const flag = vi.mocked(analytics.isFeatureEnabled);

afterEach(() => flag.mockReset());

describe("isAndroidChrome", () => {
  it.each([
    ["Android Chrome", UA.androidChrome, true],
    ["Android WebView", UA.androidWebView, false],
    ["Samsung Internet", UA.samsung, false],
    ["Firefox for Android", UA.firefoxAndroid, false],
    ["iOS Safari", UA.iosSafari, false],
    ["desktop Chrome", UA.desktopChrome, false],
    ["X's in-app browser on Android", UA.xInAppAndroid, false],
  ])("%s → %s", (_name, ua, expected) => {
    expect(isAndroidChrome(ua)).toBe(expected);
  });
});

describe("launchUrl — user agent × flag", () => {
  it.each([
    ["Android WebView", UA.androidWebView],
    ["Samsung Internet", UA.samsung],
    ["Firefox for Android", UA.firefoxAndroid],
    ["iOS Safari", UA.iosSafari],
    ["desktop Chrome", UA.desktopChrome],
  ])("%s gets the auth URL unchanged", (_name, ua) => {
    expect(launchUrl(X_AUTH, "x", ua)).toBe(X_AUTH);
    expect(launchUrl(THREADS_AUTH, "threads", ua)).toBe(THREADS_AUTH);
  });

  it("Android Chrome with the flag explicitly true gets the Chrome intent", () => {
    flag.mockReturnValue(true);

    const url = launchUrl(X_AUTH, "x", UA.androidChrome);

    expect(url).toBe(
      "intent://x.com/i/oauth2/authorize?response_type=code&client_id=c&state=s1&code_challenge=cc" +
        "#Intent;scheme=https;package=com.android.chrome;" +
        `S.browser_fallback_url=${encodeURIComponent(X_AUTH)};end`,
    );
    expect(launchKind(url)).toBe("intent_chrome");
    expect(flag).toHaveBeenCalledWith(ANDROID_CHROME_INTENT_FLAG);
  });

  it.each([
    ["explicitly false", false],
    // A phone that blocks analytics never loads the flags, so it must not get it.
    ["undefined (flags not loaded, analytics blocked)", undefined],
  ])("Android Chrome with the flag %s goes direct", (_name, value) => {
    flag.mockReturnValue(value);

    expect(launchUrl(X_AUTH, "x", UA.androidChrome)).toBe(X_AUTH);
    expect(launchKind(X_AUTH)).toBe("direct");
  });

  it("a flag read that throws counts as OFF", () => {
    flag.mockImplementation(() => {
      throw new Error("not initialised");
    });

    expect(launchUrl(X_AUTH, "x", UA.androidChrome)).toBe(X_AUTH);
  });

  it("keeps Bluesky direct — no app claims its authorize host", () => {
    const bsky = "https://bsky.social/oauth/authorize?request_uri=urn%3Aabc";
    expect(launchUrl(bsky, "bluesky", UA.androidChrome)).toBe(bsky);
  });

  it("drops Threads' #weblink from the intent body but keeps it in the fallback", () => {
    flag.mockReturnValue(true);
    const url = launchUrl(THREADS_AUTH, "threads", UA.androidChrome);

    expect(url.startsWith(
      "intent://www.threads.com/oauth/authorize?client_id=1&scope=threads_basic&state=s2#Intent;",
    )).toBe(true);
    expect(url.split("#")).toHaveLength(2);
    expect(url).toContain(`S.browser_fallback_url=${encodeURIComponent(THREADS_AUTH)};end`);
  });
});

describe("chromeIntentUrl", () => {
  it("refuses anything that is not https", () => {
    expect(chromeIntentUrl("http://x.com/i/oauth2/authorize")).toBeNull();
    expect(chromeIntentUrl("not a url")).toBeNull();
  });
});

/** Each flag answers for itself: `{ form, intent }` → isFeatureEnabled(key). */
function flags(values: { form?: boolean; intent?: boolean }) {
  flag.mockImplementation((key: string) =>
    key === ANDROID_FORM_LAUNCH_FLAG ? values.form : key === ANDROID_CHROME_INTENT_FLAG ? values.intent : undefined,
  );
}

describe("launchesForm — X on Android, flag on", () => {
  it.each([
    ["Android Chrome", UA.androidChrome],
    ["Android WebView", UA.androidWebView],
    ["Samsung Internet", UA.samsung],
    ["Firefox for Android", UA.firefoxAndroid],
  ])("%s with X → form", (_name, ua) => {
    expect(launchesForm("x", ua)).toBe(true);
    expect(flag).toHaveBeenCalledWith(ANDROID_FORM_LAUNCH_FLAG);
  });

  it.each([
    ["undefined (flags not loaded, analytics blocked)", undefined, true],
    ["true", true, true],
    ["explicitly false — the kill switch", false, false],
  ])("flag %s → %s", (_name, value, expected) => {
    flags({ form: value });
    expect(launchesForm("x", UA.androidChrome)).toBe(expected);
  });

  it("a flag read that throws counts as ON", () => {
    flag.mockImplementation(() => {
      throw new Error("not initialised");
    });
    expect(launchesForm("x", UA.androidChrome)).toBe(true);
  });

  it("is X only: Threads and Bluesky never take the form", () => {
    expect(launchesForm("threads", UA.androidChrome)).toBe(false);
    expect(launchesForm("bluesky", UA.androidChrome)).toBe(false);
  });

  it.each([
    ["iOS Safari", UA.iosSafari],
    ["desktop Chrome", UA.desktopChrome],
  ])("%s → never, and its flag is not even read", (_name, ua) => {
    expect(launchesForm("x", ua)).toBe(false);
    expect(flag).not.toHaveBeenCalled();
  });
});

describe("planLaunch — precedence", () => {
  it("Android Chrome, X: the form first, carrying the URL itself", () => {
    expect(planLaunch(X_AUTH, "x", UA.androidChrome)).toEqual({ launch: "form", target: X_AUTH });
  });

  it("Android Chrome, X, form killed: the Chrome intent while its own flag is explicitly on", () => {
    flags({ form: false, intent: true });
    const plan = planLaunch(X_AUTH, "x", UA.androidChrome);
    expect(plan.launch).toBe("intent_chrome");
    expect(plan.target).toBe(launchUrl(X_AUTH, "x", UA.androidChrome));
  });

  it.each([
    ["false", false],
    ["unloaded", undefined],
  ])("Android Chrome, X, form killed, intent flag %s (prod with the form off): direct", (_name, intent) => {
    flags({ form: false, intent });
    expect(planLaunch(X_AUTH, "x", UA.androidChrome)).toEqual({ launch: "direct", target: X_AUTH });
  });

  it("Threads on Android Chrome keeps today's path (the intent, by its flag)", () => {
    flags({ intent: false });
    expect(planLaunch(THREADS_AUTH, "threads", UA.androidChrome)).toEqual({
      launch: "direct",
      target: THREADS_AUTH,
    });
  });

  it.each([
    ["iOS Safari", UA.iosSafari],
    ["desktop Chrome", UA.desktopChrome],
  ])("%s: direct, the URL unchanged", (_name, ua) => {
    expect(planLaunch(X_AUTH, "x", ua)).toEqual({ launch: "direct", target: X_AUTH });
    expect(planLaunch(THREADS_AUTH, "threads", ua)).toEqual({ launch: "direct", target: THREADS_AUTH });
  });
});

describe("submitAuthorizeForm", () => {
  const REPEATED =
    "https://x.com/i/oauth2/authorize?response_type=code&scope=tweet.read%20users.read&client_id=c" +
    "&scope=offline.access&state=s1&code_challenge=cc&code_challenge_method=S256#frag";

  afterEach(() => {
    window.dispatchEvent(new Event("pageshow")); // clears the navigation flag
  });

  it("submits a GET form to origin + path + hash, one hidden input per param, repeats and order kept", () => {
    const { submitted } = stubFormSubmit();

    submitAuthorizeForm(REPEATED);

    expect(submitted).toHaveLength(1);
    const [form] = submitted;
    expect(form.method).toBe("get");
    expect(form.action).toBe("https://x.com/i/oauth2/authorize#frag");
    expect(form.fields).toEqual([
      ["response_type", "code"],
      ["scope", "tweet.read users.read"],
      ["client_id", "c"],
      ["scope", "offline.access"],
      ["state", "s1"],
      ["code_challenge", "cc"],
      ["code_challenge_method", "S256"],
    ]);
    expect(form.connected).toBe(true);
    const inputs = document.querySelectorAll("form[data-oauth-launch] input");
    expect([...inputs].every((input) => (input as HTMLInputElement).type === "hidden")).toBe(true);
    expect(isNavigatingAwayNow()).toBe(true);
  });

  it("a second launch replaces the first form", () => {
    const { submitted } = stubFormSubmit();
    submitAuthorizeForm(X_AUTH);
    submitAuthorizeForm(X_AUTH);
    expect(submitted).toHaveLength(2);
    expect(document.querySelectorAll("form[data-oauth-launch]")).toHaveLength(1);
  });
});

describe("runLaunch", () => {
  it("form → the form submit, no location.assign", () => {
    const location = stubLocation();
    const { submitted } = stubFormSubmit();
    runLaunch({ launch: "form", target: X_AUTH });
    expect(submitted).toHaveLength(1);
    expect(location.assign).not.toHaveBeenCalled();
    window.dispatchEvent(new Event("pageshow"));
  });

  it.each(["direct", "intent_chrome"] as const)("%s → location.assign(target), no form", (launch) => {
    const location = stubLocation();
    const { submitted } = stubFormSubmit();
    runLaunch({ launch, target: "https://example.test/go" });
    expect(location.assign).toHaveBeenCalledExactlyOnceWith("https://example.test/go");
    expect(submitted).toHaveLength(0);
    window.dispatchEvent(new Event("pageshow"));
  });
});
