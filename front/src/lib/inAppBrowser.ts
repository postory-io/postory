export type InAppBrowserApp =
  | "X"
  | "Threads"
  | "Instagram"
  | "Facebook"
  | "Bluesky"
  | "TikTok"
  | "LinkedIn"
  | "Reddit"
  | "Google"
  | "other app";

export interface InAppBrowserInfo {
  app: InAppBrowserApp;
  os: "ios" | "android" | "other";
}

/**
 * Best-effort embedded-browser detection. This is intentionally advisory:
 * some apps (notably X on iOS) can expose the same UA as Safari, so every
 * missed detection still has the post-attempt recovery path.
 */
export function detectInAppBrowser(
  userAgent?: string,
  referrer?: string,
): InAppBrowserInfo | null {
  if (typeof window === "undefined" && userAgent === undefined) return null;

  const ua = userAgent ?? window.navigator.userAgent ?? "";
  const source = referrer ?? (typeof document === "undefined" ? "" : document.referrer);
  const os: InAppBrowserInfo["os"] = /android/i.test(ua)
    ? "android"
    : /iphone|ipad|ipod/i.test(ua)
      ? "ios"
      : "other";

  const namedSignals: Array<[RegExp, InAppBrowserApp]> = [
    [/threads|barcelona/i, "Threads"],
    [/instagram/i, "Instagram"],
    [/fban|fbav|fb_iab|fb4a|fbios|messenger/i, "Facebook"],
    [/twitterandroid|twitter for|\btwitter\b/i, "X"],
    [/bluesky/i, "Bluesky"],
    [/tiktok|musical_ly|bytedance/i, "TikTok"],
    [/linkedinapp/i, "LinkedIn"],
    [/reddit/i, "Reddit"],
    [/\bgsa\//i, "Google"],
  ];
  for (const [pattern, app] of namedSignals) {
    if (pattern.test(ua)) return { app, os };
  }

  // X's iOS WebView has historically been indistinguishable from Safari. A
  // t.co referrer is the only useful hint; false positives remain escapable
  // because the UI offers an explicit "Try in this browser" override.
  try {
    if (new URL(source).hostname === "t.co") return { app: "X", os };
  } catch {
    // Empty or non-URL referrers are normal.
  }

  const androidWebView = /;\s*wv\)|\bwv\b|version\/4\.0.*chrome/i.test(ua);
  const iosWebView =
    os === "ios" &&
    /applewebkit/i.test(ua) &&
    /mobile/i.test(ua) &&
    !/safari|crios|fxios|edgios|opios/i.test(ua);

  return androidWebView || iosWebView ? { app: "other app", os } : null;
}

/** How to carry the secure link to a real browser, and what the link does: a catalogue line. */
export function externalBrowserInstruction(info: InAppBrowserInfo | null): { id: string; defaultMessage: string } {
  if (info?.os === "ios") {
    return {
      id: "connectors.handoff.instruction_ios",
      defaultMessage:
        "Copy the secure link below, open Safari from your Home Screen, and paste the link there. The link signs you in once, returns here, and expires in 10 minutes.",
    };
  }
  if (info?.os === "android") {
    return {
      id: "connectors.handoff.instruction_android",
      defaultMessage:
        "Copy the secure link below, open Chrome or your default browser, and paste the link there. The link signs you in once, returns here, and expires in 10 minutes.",
    };
  }
  return {
    id: "connectors.handoff.instruction",
    defaultMessage:
      "Copy the secure link below, then paste it into Safari, Chrome, or your default browser. The link signs you in once, returns here, and expires in 10 minutes.",
  };
}
