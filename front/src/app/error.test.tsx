/**
 * The segment error boundary and the stale bundle.
 *
 * THE ORDERING PROBLEM: `ErrorReporter`'s class boundary in `layout.tsx` already
 * carries the stale-bundle guard, but a chunk that died with the deploy 404s
 * *while the route segment renders* — so this boundary, nested below it, catches
 * the throw first and the guard above never runs. Every occurrence observed in
 * production carries `error_origin: "app_error_boundary"` (Product analytics issue),
 * a literal only this file sets, which is how we know it.
 *
 * Two things must therefore be true here:
 *   1. a recognised stale-bundle error reloads once and is NOT reported — the
 *      tab heals itself instead of sitting on the fallback;
 *   2. the "Try again" button reloads the document for that case. `reset()`
 *      re-renders the same segment, re-requests the same missing chunk and
 *      fails again — that is the second occurrence 1.1 s after the first in the
 *      production session. Every other error still gets `reset()`.
 *
 * the analytics library is the module-level mock from `src/test/setup.ts`; the boundary,
 * `staleBundle.ts` and its sessionStorage cooldown are real.
 */
import { fireEvent, screen } from "@testing-library/react";
import analytics from "@/lib/analytics";
import { beforeEach, describe, expect, it, vi, type Mock } from "vitest";

import RouteError from "@/app/[lang]/error";
import { __resetStaleBundleLatch } from "@/lib/staleBundle";
import { stubLocation, type LocationStub } from "@/test/fakes/browser";
import { renderWithProviders } from "@/test/render";

/** The exact shape prod sent us: a Turbopack chunk the new deploy removed. */
function chunkLoadError(): Error & { digest?: string } {
  const err = new Error(
    "Failed to load chunk /_next/static/chunks/22vk6qrdpvjmo.js from module 964893",
  );
  err.name = "ChunkLoadError";
  return err;
}

const RELOAD_KEY = "postory.staleBundleReloadedAt";

let location: LocationStub;
let reset: Mock<() => void>;
const captured = analytics.captureException as unknown as ReturnType<typeof vi.fn>;

beforeEach(() => {
  captured.mockClear();
  window.sessionStorage.clear();
  // Module state, not storage: the latch only resets on a real document load,
  // which a test run never gets.
  __resetStaleBundleLatch();
  location = stubLocation("http://localhost:3000/calendar");
  reset = vi.fn<() => void>();
});

describe("app/error.tsx and a bundle that outlived its deploy", () => {
  it("reloads once for a dead chunk and does not report it", () => {
    renderWithProviders(<RouteError error={chunkLoadError()} reset={reset} />);

    expect(location.reload).toHaveBeenCalledTimes(1);
    expect(captured).not.toHaveBeenCalled();
    // The cooldown was armed, so the duplicate Turbopack reports that follow
    // within the second cannot start a second reload.
    expect(window.sessionStorage.getItem(RELOAD_KEY)).toBeTruthy();
  });

  it("still reports anything that is not a stale bundle, tagged as this boundary", () => {
    const err = new Error("Cannot read properties of null (reading 'id')") as Error & {
      digest?: string;
    };
    err.digest = "3517938229";

    renderWithProviders(<RouteError error={err} reset={reset} />);

    expect(location.reload).not.toHaveBeenCalled();
    expect(captured).toHaveBeenCalledTimes(1);
    expect(captured).toHaveBeenCalledWith(err, {
      source: "frontend",
      error_origin: "app_error_boundary",
      digest: "3517938229",
      page_url: "/calendar",
    });
  });

  it("makes 'Try again' a document reload for a dead chunk, never reset()", () => {
    renderWithProviders(<RouteError error={chunkLoadError()} reset={reset} />);
    // The effect's own recovery reload already happened; the click must add one.
    const before = location.reload.mock.calls.length;

    fireEvent.click(screen.getByRole("button", { name: /try again/i }));

    expect(location.reload.mock.calls.length).toBe(before + 1);
    // reset() re-renders the segment and re-requests the chunk that is gone.
    expect(reset).not.toHaveBeenCalled();
  });

  it("keeps 'Try again' on reset() for every other error", () => {
    renderWithProviders(<RouteError error={new Error("boom")} reset={reset} />);

    fireEvent.click(screen.getByRole("button", { name: /try again/i }));

    expect(reset).toHaveBeenCalledTimes(1);
    expect(location.reload).not.toHaveBeenCalled();
  });
});
