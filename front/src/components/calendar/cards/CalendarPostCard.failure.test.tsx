/**
 * A failed card says why — worded from the row's failure code, never the
 * server's `last_error` (signal 7fbed5: raw platform text reached the planner).
 */
import { describe, expect, test, vi } from "vitest";

import { failedPost } from "@/test/factories";
import { renderWithProviders, screen } from "@/test/render";

import { CalendarPostCard } from "./CalendarPostCard";
import { hintOf } from "@/test/support/hint";

describe("a failed calendar card", () => {
  test("words its code", () => {
    renderWithProviders(<CalendarPostCard item={failedPost("rate_limited")} layout="rich" onClick={vi.fn()} />);
    expect(
      screen.getByText("The platform's posting limit was reached. Wait a while, then retry."),
    ).toBeInTheDocument();
  });

  test("a row with no known code reads the generic line", () => {
    renderWithProviders(<CalendarPostCard item={failedPost(null)} layout="rich" onClick={vi.fn()} />);
    expect(screen.getByText("Publishing failed. Try publishing again.")).toBeInTheDocument();
  });

  test.each(["card", "row"] as const)("a Week / Month %s says why on hover of its status, not as a line", (layout) => {
    renderWithProviders(<CalendarPostCard item={failedPost("rate_limited")} layout={layout} onClick={vi.fn()} />);
    // Not a visible line: only the status icon's hint and its label say it.
    expect(screen.queryAllByText(/posting limit/)).toHaveLength(0);
    const status = screen.getByTestId("card-status-icon");
    expect(status.getAttribute("aria-label")).toMatch(/^Failed · .*posting limit/);
    expect(hintOf(status)).toMatch(/^Failed · .*posting limit/);
  });
});
