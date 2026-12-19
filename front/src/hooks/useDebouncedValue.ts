"use client";

import { useEffect, useState } from "react";

/**
 * The value, `delay` ms after it last changed.
 *
 * For a controlled input whose value drives a request: the input keeps the RAW
 * state so typing stays instant, and only this settled copy is allowed to start
 * work. Returning a second value rather than delaying the input's own state is
 * the whole point — a debounced `onChange` makes the field itself lag.
 *
 * Clearing skips the wait: "I cancelled the search" should put the unfiltered
 * list back at once, not after another delay. Every other value, including
 * going back to a previous one, takes the full delay.
 */
export function useDebouncedValue(value: string, delay = 300): string {
  const [settled, setSettled] = useState(value);

  useEffect(() => {
    if (value === settled) return;
    const timer = window.setTimeout(
      () => setSettled(value),
      value === "" ? 0 : delay,
    );
    return () => window.clearTimeout(timer);
  }, [value, delay, settled]);

  return settled;
}
