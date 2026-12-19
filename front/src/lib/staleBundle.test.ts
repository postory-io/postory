import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  __resetStaleBundleLatch,
  isStaleBundleError,
  recoverFromStaleBundle,
  recoverIfStaleBundle,
} from "@/lib/staleBundle";

/**
 * The reload is the dangerous half: a page that reloads itself in a loop is far
 * worse than the broken tab it was meant to rescue. So the loop guard is tested
 * harder than the happy path, and the matcher is tested for what it must NOT
 * match — a generic network blip must never trigger a navigation.
 */

function stubReload() {
  const reload = vi.fn();
  Object.defineProperty(window, "location", {
    configurable: true,
    value: { ...window.location, reload },
  });
  return reload;
}

beforeEach(() => {
  window.sessionStorage.clear();
  __resetStaleBundleLatch();
  vi.restoreAllMocks();
});

describe("isStaleBundleError", () => {
  it("recognises the shapes browsers actually emit for a missing chunk", () => {
    const chunkErr = new Error("Loading chunk 4823 failed.");
    chunkErr.name = "ChunkLoadError";

    expect(isStaleBundleError(chunkErr)).toBe(true);
    expect(
      isStaleBundleError(new Error("Failed to load chunk /_next/static/chunks/x.js")),
    ).toBe(true);
    expect(
      isStaleBundleError(
        new Error("Failed to fetch dynamically imported module: https://x/y.js"),
      ),
    ).toBe(true);
    expect(
      isStaleBundleError(new Error("Importing a module script failed.")),
    ).toBe(true);
    expect(isStaleBundleError("ChunkLoadError: Loading chunk 12 failed")).toBe(true);
  });

  it("does NOT match ordinary failures — those must never reload the page", () => {
    expect(isStaleBundleError(new Error("Failed to fetch"))).toBe(false);
    expect(isStaleBundleError(new Error("NetworkError when attempting to fetch"))).toBe(
      false,
    );
    expect(isStaleBundleError(new TypeError("x.find is not a function"))).toBe(false);
    expect(isStaleBundleError(null)).toBe(false);
    expect(isStaleBundleError(undefined)).toBe(false);
    expect(isStaleBundleError({})).toBe(false);
    expect(isStaleBundleError("")).toBe(false);
  });
});

describe("recoverFromStaleBundle", () => {
  it("reloads once", () => {
    const reload = stubReload();
    expect(recoverFromStaleBundle()).toBe(true);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("refuses to reload again inside the cooldown — the loop guard", () => {
    const reload = stubReload();
    expect(recoverFromStaleBundle()).toBe(true);

    // A failed reload would re-run this immediately on the fresh document.
    expect(recoverFromStaleBundle()).toBe(false);
    expect(recoverFromStaleBundle()).toBe(false);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("reloads again once the cooldown has passed", () => {
    const reload = stubReload();
    expect(recoverFromStaleBundle()).toBe(true);

    const later = Date.now() + 61_000;
    vi.spyOn(Date, "now").mockReturnValue(later);
    expect(recoverFromStaleBundle()).toBe(true);
    expect(reload).toHaveBeenCalledTimes(2);
  });

  it("does not reload when sessionStorage is unavailable", () => {
    const reload = stubReload();
    const real = Object.getOwnPropertyDescriptor(window, "sessionStorage");
    // Replace the whole property: jsdom's `sessionStorage` getter does not hand
    // back the same object each access, so spying on one access's `setItem`
    // leaves the code under test talking to a different, working Storage.
    Object.defineProperty(window, "sessionStorage", {
      configurable: true,
      get() {
        throw new Error("storage blocked");
      },
    });
    try {
      // No storage means no loop protection, so a broken page beats an endless one.
      expect(recoverFromStaleBundle()).toBe(false);
      expect(reload).not.toHaveBeenCalled();
    } finally {
      if (real) Object.defineProperty(window, "sessionStorage", real);
    }
  });
});

describe("recoverIfStaleBundle", () => {
  it("only acts on a stale-bundle error", () => {
    const reload = stubReload();

    expect(recoverIfStaleBundle(new TypeError("x.find is not a function"))).toBe(false);
    expect(reload).not.toHaveBeenCalled();

    expect(recoverIfStaleBundle(new Error("Failed to load chunk /_next/a.js"))).toBe(
      true,
    );
    expect(reload).toHaveBeenCalledTimes(1);
  });
});

/**
 * Turbopack reports one dead chunk several times in the same second, and the
 * cooldown blocks every repeat. Blocking the *reload* is right; reporting the
 * repeat as an unrecovered failure is not — that is what kept product analytics issue
 * alive after the recovery itself already worked.
 */
describe("recoverIfStaleBundle: duplicates vs a reload that did not help", () => {
  it("stays silent for repeats of a failure it is already reloading for", () => {
    const reload = stubReload();
    const err = new Error("Failed to load chunk /_next/static/chunks/a.js");

    expect(recoverIfStaleBundle(err)).toBe(true);
    expect(reload).toHaveBeenCalledTimes(1);

    // Turbopack's retries land while the reload is still in flight.
    expect(recoverIfStaleBundle(err)).toBe(true);
    expect(recoverIfStaleBundle(err)).toBe(true);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("reports when a PREVIOUS page already reloaded and it failed again", () => {
    const reload = stubReload();
    // A reload happened moments ago; this is a fresh document, so the latch is
    // clear but the cooldown is still active.
    window.sessionStorage.setItem(
      "postory.staleBundleReloadedAt",
      String(Date.now()),
    );

    expect(
      recoverIfStaleBundle(
        new Error("Failed to load chunk /_next/static/chunks/a.js"),
      ),
    ).toBe(false);
    expect(reload).not.toHaveBeenCalled();
  });

  it("still reports things that were never stale-bundle errors", () => {
    stubReload();
    expect(recoverIfStaleBundle(new Error("Failed to fetch"))).toBe(false);
    expect(recoverIfStaleBundle(null)).toBe(false);
  });

  it("reports rather than reloads blindly when storage is unavailable", () => {
    const reload = stubReload();
    const real = Object.getOwnPropertyDescriptor(window, "sessionStorage");
    // Same reason as the reload suite above: the getter must be replaced
    // wholesale, since spying on one access leaves the code under test talking
    // to a different, working Storage.
    Object.defineProperty(window, "sessionStorage", {
      configurable: true,
      get() {
        throw new Error("storage blocked");
      },
    });
    try {
      expect(
        recoverIfStaleBundle(
          new Error("Failed to load chunk /_next/static/chunks/a.js"),
        ),
      ).toBe(false);
      expect(reload).not.toHaveBeenCalled();
    } finally {
      if (real) Object.defineProperty(window, "sessionStorage", real);
    }
  });

  it("still rescues a long-lived tab once the cooldown has passed", () => {
    const reload = stubReload();
    const err = new Error("Failed to load chunk /_next/static/chunks/a.js");
    expect(recoverIfStaleBundle(err)).toBe(true);

    // The latch must not outlive the cooldown as a reload guard, or a tab open
    // across a later deploy would never recover.
    vi.spyOn(Date, "now").mockReturnValue(Date.now() + 61_000);
    expect(recoverIfStaleBundle(err)).toBe(true);
    expect(reload).toHaveBeenCalledTimes(2);
  });
});
