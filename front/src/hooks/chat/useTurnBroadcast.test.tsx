/**
 * A chat turn that ends refetches the sidebar credit balance. The
 * hook announces it with `notifyCreditsSpent()`; `CalendarGateProvider` (its
 * own test) refetches on that event.
 */
import { renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { ProcessingSessionProvider } from "@/contexts/ProcessingSessionContext";
import { CREDITS_SPENT_EVENT } from "@/services/usage";

import { useTurnBroadcast } from "./useTurnBroadcast";

let spent: number;
const onSpent = () => { spent++; };

beforeEach(() => {
  spent = 0;
  window.addEventListener(CREDITS_SPENT_EVENT, onSpent);
});

afterEach(() => {
  window.removeEventListener(CREDITS_SPENT_EVENT, onSpent);
});

const wrapper = ({ children }: { children: ReactNode }) => (
  <ProcessingSessionProvider>{children}</ProcessingSessionProvider>
);

describe("useTurnBroadcast", () => {
  it("announces credits spent once when a turn ends, never on load or start", () => {
    const { rerender } = renderHook(
      ({ processing }) => useTurnBroadcast("s-1", processing),
      { wrapper, initialProps: { processing: false } },
    );
    expect(spent).toBe(0);

    rerender({ processing: true });
    expect(spent).toBe(0);

    rerender({ processing: false });
    expect(spent).toBe(1);

    rerender({ processing: false });
    expect(spent).toBe(1);
  });
});
