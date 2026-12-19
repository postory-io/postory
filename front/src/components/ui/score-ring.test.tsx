import { act, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const motionState = vi.hoisted(() => ({ reduced: false, stop: vi.fn(), animate: vi.fn() }));
vi.mock("framer-motion", async (importOriginal) => {
  const actual = await importOriginal<typeof import("framer-motion")>();
  return {
    ...actual,
    useReducedMotion: () => motionState.reduced,
    animate: motionState.animate,
  };
});

import { ScoreRing } from "./score-ring";

describe("presentational ScoreRing", () => {
  it("uses caller semantics, keeps the sweep and stops animation on unmount", () => {
    motionState.reduced = false;
    motionState.animate.mockReturnValue({ stop: motionState.stop });
    const view = render(<ScoreRing score={72} stroke="rebeccapurple" label="Profile score 72" size={80} />);
    const ring = screen.getByRole("img", { name: "Profile score 72" });
    expect(ring).toHaveStyle({ width: "80px", height: "80px" });
    expect(ring.querySelectorAll("circle")[1]).toHaveAttribute("stroke", "rebeccapurple");
    expect(motionState.animate).toHaveBeenCalledWith(expect.anything(), 72, {
      duration: 0.9, ease: [0.22, 1, 0.36, 1],
    });
    view.unmount();
    expect(motionState.stop).toHaveBeenCalledOnce();
  });

  it("jumps to the clamped score with reduced motion and handles absent scores", async () => {
    motionState.reduced = true;
    const view = render(<ScoreRing score={120} stroke="currentColor" label="Score" />);
    await act(async () => {});
    await waitFor(() => expect(screen.getByRole("img")).toHaveTextContent(/^100$/));
    expect(motionState.animate).not.toHaveBeenCalled();
    view.rerender(<ScoreRing score={null} stroke="currentColor" label="No score" />);
    expect(screen.getByRole("img", { name: "No score" })).toHaveTextContent(/^—$/);
    expect(motionState.animate).not.toHaveBeenCalled();
  });
});
