import { CAPTURE_BOOT_SCRIPT, takeCapture } from "./captureStash";

/** The root layout's boot script, run as the server HTML runs it: before any bundle. */
function boot(url: string) {
  window.history.replaceState(null, "", url);
  new Function(CAPTURE_BOOT_SCRIPT)();
}

describe("capture boot script", () => {
  beforeEach(() => window.sessionStorage.clear());

  it("moves /app's capture to this tab's stash and out of the URL, before product analytics reads it", () => {
    boot("/app?from=x#postory-capture=eyJ2IjoxfQ&keep=1");
    expect(window.location.pathname + window.location.search + window.location.hash).toBe("/app?from=x#keep=1");
    expect(takeCapture()).toBe("eyJ2IjoxfQ");
    expect(takeCapture()).toBeNull();
  });

  it("leaves no empty fragment and decodes a percent-encoded value", () => {
    boot("/app#postory-capture=ab%2Dcd");
    expect(window.location.href.endsWith("/app")).toBe(true);
    expect(takeCapture()).toBe("ab-cd");
  });

  it("touches no other page and no /app without a capture", () => {
    boot("/login#postory-capture=abc");
    expect(window.location.hash).toBe("#postory-capture=abc");
    boot("/app#other=1");
    expect(window.location.hash).toBe("#other=1");
    expect(takeCapture()).toBeNull();
  });
});
