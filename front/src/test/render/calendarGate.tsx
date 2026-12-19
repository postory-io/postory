/**
 * `renderWithCalendarGate` — every calendar component throws without it
 * (`useCalendarGate` has no default value), so this is the most-used fixture in
 * the calendar section.
 *
 * It mounts the REAL `CalendarGateProvider`, seeded through MSW: the provider
 * derives `locked` from `GET /api/usage/me` (`enforcement_enabled` AND the
 * `content_calendar` feature flag), exactly as in production. That means `locked`
 * flips ASYNCHRONOUSLY — assert with `await waitFor(...)`, or use the
 * `calendarGateMock` recipe below when the gate is a seam rather than the subject.
 *
 * NOTE: `CalendarGateContext` itself is not exported from the app, so a
 * value-injection wrapper is impossible; the module mock is the only way to
 * assert "was the gate consulted?" synchronously.
 */
import type { ReactElement } from "react";
import { vi } from "vitest";

import { CalendarGateProvider } from "@/contexts/CalendarGateContext";

import { server } from "../msw/server";
import { usageHandlers } from "@/test/msw/handlers/billing";
import { paidUsageFixture, unenforcedUsageFixture, usageFixture } from "@/test/factories/usage";
import { makeUser } from "../factories/user";
import { renderWith, type RenderWithOptions } from "./providers";

export interface CalendarGateOptions extends Omit<RenderWithOptions, "auth" | "wrappers"> {
  /** `true` -> Free plan without the flag. `false` -> a paid plan with it. */
  locked?: boolean;
  /** Admin / master-switch-off: `enforcement_enabled: false`, never locked. */
  unenforced?: boolean;
  auth?: RenderWithOptions["auth"];
}

export function renderWithCalendarGate(ui: ReactElement, options: CalendarGateOptions = {}) {
  const { locked = false, unenforced = false, auth, ...renderOptions } = options;
  const usage = unenforced
    ? unenforcedUsageFixture()
    : locked
      ? usageFixture()
      : paidUsageFixture();
  server.use(...usageHandlers(usage));

  return renderWith(ui, {
    ...renderOptions,
    // The provider only probes usage for an authenticated user.
    auth: auth ?? { user: makeUser({ plan: locked ? "free" : "pro" }) },
    wrappers: [CalendarGateProvider],
  });
}

/**
 * The module-mock recipe for component tests where the gate is a SEAM.
 * `vi.mock` is hoisted above imports, so the state object must come from
 * `vi.hoisted`:
 *
 *   const gate = vi.hoisted(() => ({ locked: false, blockWrite: vi.fn(() => false) }));
 *   vi.mock("@/contexts/CalendarGateContext", () => ({
 *     useCalendarGate: () => gate,
 *     CalendarGateProvider: ({ children }: { children: React.ReactNode }) => children,
 *   }));
 *   // ...then assert the write handler consulted it:
 *   expect(gate.blockWrite).toHaveBeenCalled();
 *
 * `calendarGateValue(locked)` builds the same object outside a hoisted block.
 */
export function calendarGateValue(locked = false) {
  return { locked, blockWrite: vi.fn(() => locked) };
}
