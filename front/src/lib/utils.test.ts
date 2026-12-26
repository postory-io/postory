/**
 * `cn` is called by essentially every component in the app. It is `clsx` +
 * `tailwind-merge`, and the tailwind-merge half is the part with behaviour: a
 * caller-supplied class must WIN over the component's own default, which is the
 * whole mechanism behind every `className` prop in `components/ui`.
 */
import { describe, expect, test } from "vitest";

import { cn } from "./utils";

describe("cn", () => {
  // The conflict-resolution contract: last one wins, per utility group.
  test("a later conflicting utility replaces the earlier one", () => {
    expect(cn("p-2", "p-4")).toBe("p-4");
    expect(cn("text-red-500", "text-blue-500")).toBe("text-blue-500");
  });

  // `font-title` is a weight: it must keep `font-display` (a family) and
  // replace another weight.
  test("font-title merges as a font weight", () => {
    expect(cn("font-display font-title")).toBe("font-display font-title");
    expect(cn("font-display font-title", "font-bold")).toBe("font-display font-bold");
    expect(cn("font-semibold", "font-title")).toBe("font-title");
  });
});
