import { describe, expect, it } from "vitest";

import { detectInAppBrowser, externalBrowserInstruction } from "./inAppBrowser";

describe("in-app browser detection", () => {
  it.each([
    ["Instagram", "Mozilla/5.0 (iPhone) AppleWebKit/605 Mobile/15E Instagram 400.0"],
    ["Threads", "Mozilla/5.0 (iPhone) AppleWebKit/605 Mobile/15E Barcelona 350.0"],
    ["Facebook", "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537 [FBAN/FB4A;FBAV/1]"],
    ["X", "Mozilla/5.0 (Linux; Android 14) TwitterAndroid/10.2"],
    ["Bluesky", "Mozilla/5.0 (iPhone) AppleWebKit/605 Mobile/15E Bluesky/1.90"],
    ["TikTok", "Mozilla/5.0 (Linux; Android 14) musical_ly_2026"],
    ["LinkedIn", "Mozilla/5.0 (iPhone) LinkedInApp/9.0"],
  ])("detects %s", (expected, ua) => {
    expect(detectInAppBrowser(ua, "")?.app).toBe(expected);
  });

  it("detects generic Android and iOS WebViews", () => {
    expect(
      detectInAppBrowser(
        "Mozilla/5.0 (Linux; Android 14; Pixel 8 Build/X; wv) AppleWebKit/537 Chrome/126 Mobile Safari/537",
        "",
      )?.app,
    ).toBe("other app");
    expect(
      detectInAppBrowser(
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148",
        "",
      )?.app,
    ).toBe("other app");
  });

  it("does not classify normal Safari or Chrome as embedded", () => {
    expect(
      detectInAppBrowser(
        "Mozilla/5.0 (iPhone) AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1",
        "",
      ),
    ).toBeNull();
    expect(
      detectInAppBrowser(
        "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/126.0 Mobile Safari/537.36",
        "",
      ),
    ).toBeNull();
  });

  it("uses the t.co referrer as the fallback X signal", () => {
    const result = detectInAppBrowser(
      "Mozilla/5.0 (iPhone) AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1",
      "https://t.co/example",
    );
    expect(result).toEqual({ app: "X", os: "ios" });
    expect(externalBrowserInstruction(result).defaultMessage).toMatch(/open Safari/);
  });
});
