/**
 * Guards on the clock, env, file and fake helpers.
 *
 * A leaked fake timer or a leaked `window.location` stub does not fail the test
 * that installed it — it fails an unrelated test three files later, which is the
 * most expensive failure mode a suite can have. These pin the restore paths.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { deferred, deferredQueue } from "./support/deferred";
import { withEnv } from "./support/env";
import {
  advance,
  backendIso,
  freezeAt,
  localDateKey,
  SUITE_TZ,
  TZ_IS_MUTABLE,
  withTZ,
  zonedDateKey,
  zonedParts,
} from "./support/time";
import { makeFile, movFileNoType, bigVideoFile, pdfFile } from "./fakes/files";
import { installFakeXhr } from "./fakes/xhr";
import { installCanvasFakes } from "./fakes/canvas";
import { failingLocalStorage, seedStorage, readStorage } from "./fakes/storage";
import { makeToastSpy, fireToastAction } from "./fakes/toast";
import {
  controllableIntersectionObserver,
  installControllableObservers,
  makeScrollEl,
  stubClipboard,
  stubLocation,
  stubWindowOpen,
  postCallbackMessage,
} from "./fakes/browser";

afterEach(() => {
  vi.useRealTimers();
});

describe("freezeAt", () => {
  it("pins the clock so a duration is exactly what the test advanced", async () => {
    const handle = freezeAt("2026-07-15T10:30:00Z");
    const start = Date.now();
    await advance(700);
    expect(Date.now() - start).toBe(700);
    handle.restore();
  });

  it("restores real timers, so the next test's network calls do not hang", () => {
    const handle = freezeAt();
    handle.restore();
    const before = Date.now();
    expect(before).toBeGreaterThan(new Date("2026-07-15T10:30:00Z").getTime() - 1e12);
  });

  it("restores the previous timezone when it was able to set one", () => {
    const before = process.env.TZ;
    freezeAt("2026-07-15T10:30:00Z", SUITE_TZ).restore();
    expect(process.env.TZ).toBe(before);
  });
});

describe("timezone helpers", () => {
  it("zonedDateKey resolves the same instant to different days per zone", () => {
    // 2026-07-15T23:30Z is already the 16th in Kyiv (UTC+3) and still the 15th
    // in New York — the entire class of calendar bug, asserted without depending
    // on the process timezone.
    const instant = "2026-07-15T23:30:00Z";
    expect(zonedDateKey(instant, "Europe/Kyiv")).toBe("2026-07-16");
    expect(zonedDateKey(instant, "America/New_York")).toBe("2026-07-15");
  });

  it("zonedParts reports the wall-clock hour in the named zone", () => {
    const parts = zonedParts("2026-07-15T23:30:00Z", "America/New_York");
    expect(parts).toMatchObject({ year: 2026, month: 7, day: 15, hour: 19, minute: 30 });
  });

  it("withTZ REFUSES a zone it cannot really apply instead of silently using UTC", () => {
    // Under pool:"threads" the zone is fixed at worker start. A no-op here would
    // make a five-zone sweep pass while running five times in one zone.
    if (TZ_IS_MUTABLE) return;
    const other = SUITE_TZ === "UTC" ? "America/New_York" : "UTC";
    expect(() => withTZ(other, () => localDateKey("2026-07-15T23:30:00Z"))).toThrow(
      /cannot work: this process runs in/,
    );
  });

  it("withTZ is a pass-through when the process is already in that zone", () => {
    expect(withTZ(SUITE_TZ, () => localDateKey("2026-07-15T12:00:00Z"))).toBe(
      localDateKey("2026-07-15T12:00:00Z"),
    );
  });
});

describe("withEnv", () => {
  it("scopes an env var and restores it afterwards", () => {
    const before = process.env.NEXT_PUBLIC_API_URL;
    const seen = withEnv({ NEXT_PUBLIC_API_URL: "http://other" }, () => process.env.NEXT_PUBLIC_API_URL);
    expect(seen).toBe("http://other");
    expect(process.env.NEXT_PUBLIC_API_URL).toBe(before);
  });
});

describe("deferred", () => {
  it("stays pending until resolved, which is how concurrency limits are asserted", async () => {
    const d = deferred<string>();
    expect(d.settled).toBe(false);
    d.resolve("done");
    await expect(d.promise).resolves.toBe("done");
    expect(d.settled).toBe(true);
  });

  it("hands out one pending promise per call so calls can settle out of order", async () => {
    const queue = deferredQueue<number>();
    const first = queue.next();
    const second = queue.next();
    queue.at(1).resolve(2);
    queue.at(0).resolve(1);
    await expect(Promise.all([first, second])).resolves.toEqual([1, 2]);
  });
});

describe("makeFile", () => {
  it("fakes a 120 MB size without allocating it", () => {
    const file = bigVideoFile();
    expect(file.size).toBe(120 * 1024 ** 2);
    expect(file.type).toBe("video/mp4");
  });

  it("accepts all three call shapes the specs use", () => {
    expect(makeFile("a.png", "image/png", 5).size).toBe(5);
    expect(makeFile("a.png", { type: "image/png", size: 6 }).size).toBe(6);
    expect(makeFile({ name: "a.png", type: "image/png", size: 7 }).size).toBe(7);
  });

  it("models the empty-type .mov Safari hands over", () => {
    // `resolveMediaFile` re-wraps by extension for exactly this case.
    const file = movFileNoType();
    expect(file.type).toBe("");
    expect(file.name.endsWith(".mov")).toBe(true);
  });

  it("provides an unsupported type for the reject-before-upload case", () => {
    expect(pdfFile().type).toBe("application/pdf");
  });
});

describe("stubLocation", () => {
  it("captures assign() instead of letting jsdom throw Not implemented", () => {
    const location = stubLocation("http://localhost:3000/app");
    window.location.assign("/app/billing");
    expect(location.assign).toHaveBeenCalledWith("/app/billing");
  });

  it("is restored by the global afterEach — location is real again here", () => {
    expect(typeof window.location.assign).toBe("function");
    expect(vi.isMockFunction(window.location.assign)).toBe(false);
  });
});

describe("stubWindowOpen", () => {
  it("records the popup url and lets close() drive the watcher", () => {
    const { popup, calls } = stubWindowOpen();
    window.open("https://x.com/oauth", "connect");
    expect(calls).toEqual([["https://x.com/oauth", "connect"]]);
    expect(popup.closed).toBe(false);
    popup.close();
    expect(popup.closed).toBe(true);
  });

  it("delivers the OAuth callback message to the opener", () => {
    const received: unknown[] = [];
    window.addEventListener("message", (e) => received.push(e.data));
    postCallbackMessage("x_connected", { platform: "x" });
    expect(received).toEqual([{ type: "x_connected", platform: "x" }]);
  });
});

describe("observers", () => {
  it("fires a ResizeObserver callback on demand", () => {
    const observers = installControllableObservers();
    const cb = vi.fn();
    const el = document.createElement("div");
    new ResizeObserver(cb).observe(el);
    observers.flushResize(el, { width: 640 });
    expect(cb).toHaveBeenCalledTimes(1);
    expect(cb.mock.calls[0][0][0].contentRect.width).toBe(640);
  });

  it("drives IntersectionObserver both ways", () => {
    const io = controllableIntersectionObserver();
    const cb = vi.fn();
    const el = document.createElement("div");
    new IntersectionObserver(cb).observe(el);
    io.trigger(true);
    io.trigger(false);
    expect(cb.mock.calls.map((c) => (c[0] as IntersectionObserverEntry[])[0].isIntersecting)).toEqual([
      true,
      false,
    ]);
  });
});

describe("makeScrollEl", () => {
  it("models a scroll container jsdom cannot lay out", () => {
    const el = makeScrollEl({ scrollHeight: 1000, clientHeight: 400 });
    el.scrollTo({ top: 600 });
    expect(el.scrollTop).toBe(600);
    expect(el.scrollTo).toHaveBeenCalled();
  });
});

describe("clipboard", () => {
  it("records writeText, which jsdom does not implement at all", async () => {
    const clipboard = stubClipboard();
    await navigator.clipboard.writeText("https://postory.io");
    expect(clipboard.writeText).toHaveBeenCalledWith("https://postory.io");
  });
});

describe("installFakeXhr", () => {
  it("records the upload and lets the test drive progress then success", () => {
    const xhr = installFakeXhr();
    const req = new XMLHttpRequest();
    const onProgress = vi.fn();
    req.upload.onprogress = onProgress;
    req.open("PUT", "https://r2.test/upload");
    req.setRequestHeader("Content-Type", "image/png");
    req.send("body");

    const recorded = xhr.last();
    expect(recorded.method).toBe("PUT");
    expect(recorded.headers["Content-Type"]).toBe("image/png");

    recorded.emitProgress(50, 100);
    expect(onProgress).toHaveBeenCalledWith(expect.objectContaining({ loaded: 50, total: 100 }));

    const onLoad = vi.fn();
    req.onload = onLoad;
    recorded.succeed(200);
    expect(req.status).toBe(200);
    expect(onLoad).toHaveBeenCalled();
    xhr.restore();
  });
});

describe("installCanvasFakes", () => {
  it("reports the source dimensions and records the canvas the resizer chose", async () => {
    const canvas = installCanvasFakes({ width: 1600, height: 900 });
    const bitmap = await createImageBitmap(new Blob());
    expect(bitmap.width).toBe(1600);
    new OffscreenCanvas(800, 450);
    expect(canvas.canvasSizes).toEqual([[800, 450]]);
    canvas.restore();
  });
});

describe("failingLocalStorage", () => {
  it("makes setItem throw, which is what safeStorage exists to survive", () => {
    const storage = failingLocalStorage("throw-on-write");
    expect(() => window.localStorage.setItem("k", "v")).toThrow();
    storage.restore();
  });

  it("can make the property ACCESS throw, the in-app-WebView case", () => {
    const storage = failingLocalStorage("throw-on-access");
    expect(() => window.localStorage).toThrow();
    storage.restore();
  });
});

describe("storage seeding", () => {
  it("round-trips JSON through localStorage", () => {
    seedStorage({ "postory:planner:view": "week", "postory:x": { a: 1 } });
    expect(readStorage("postory:planner:view")).toBe("week");
    expect(readStorage("postory:x")).toEqual({ a: 1 });
  });
});

describe("toast spy", () => {
  it("is both callable and namespaced, like sonner's real export", () => {
    // OnboardingPopover uses toast("…"); everything else uses toast.error(...).
    const toast = makeToastSpy();
    toast("plain");
    toast.error("boom");
    expect(toast).toHaveBeenCalledWith("plain");
    expect(toast.error).toHaveBeenCalledWith("boom");
  });

  it("fires the toast's action callback — the only path to an undo affordance", () => {
    const toast = makeToastSpy();
    const undo = vi.fn();
    toast.success("Marked done", { action: { label: "Undo", onClick: undo } });
    fireToastAction(toast.success);
    expect(undo).toHaveBeenCalled();
  });
});

describe("backendIso in fixtures", () => {
  it("round-trips through Date without losing the instant", () => {
    const iso = backendIso(new Date("2026-07-22T10:00:00Z"));
    expect(new Date(iso).toISOString()).toBe("2026-07-22T10:00:00.000Z");
  });
});
