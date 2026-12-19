/**
 * The sign-in pages' left half: one display line, a quiet
 * "Loved by creators" label, the creators' real quotes moving as a wall. Its loop copies
 * are visual only: a screen reader and the Tab key meet every quote once.
 */
import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { setPathname } from "@/test/setup";
import { renderWithProviders } from "@/test/render";
import { TESTIMONIALS } from "@/components/social-proof/testimonials";

import { AuthShowcase } from "./AuthShowcase";

describe("AuthShowcase", () => {

  it("reads out and tabs to every quote once; the loop copies are hidden", () => {
    setPathname("/login");
    const { container } = renderWithProviders(<AuthShowcase />);

    const readable = [...container.querySelectorAll(".pa-wall .pf-voice")].filter(
      (card) => !card.closest("[aria-hidden='true']"),
    );
    expect(readable.map((card) => card.querySelector("a")?.getAttribute("href"))).toEqual(
      TESTIMONIALS.map((v) => v.href),
    );

    const tabbable = [...container.querySelectorAll<HTMLAnchorElement>(".pa-wall a")].filter(
      (link) => link.tabIndex !== -1,
    );
    expect(tabbable).toHaveLength(TESTIMONIALS.length);
    tabbable.forEach((link) => expect(link.closest("[aria-hidden='true']")).toBeNull());
  });

});
