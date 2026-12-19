/**
 * The "You can't add in the past" bubble of an elapsed cell: on the empty
 * cell only — never over a card or a control in it (a card there has its own
 * hover, the peek) — and never back from before it went inactive.
 */
import { describe, expect, test } from "vitest";
import { createPortal } from "react-dom";

import { fireEvent, renderWithProviders, screen } from "@/test/render";

import { PastSlotTooltip } from "./PastSlotTooltip";

const BUBBLE = "You can't add in the past";

function Cell({ active }: { active: boolean }) {
  return (
    <PastSlotTooltip active={active}>
      <div data-testid="cell">
        <div data-testid="calendar-post-card">a post</div>
        {createPortal(<div data-testid="post-peek"><p>Preview caption</p></div>, document.body)}
        <button type="button">more</button>
        {createPortal(<div role="dialog"><p>Delete permanently?</p></div>, document.body)}
      </div>
    </PastSlotTooltip>
  );
}

describe("PastSlotTooltip", () => {
  test("shows over the empty cell, not over a card or a button in it", () => {
    renderWithProviders(<Cell active />);
    fireEvent.mouseMove(screen.getByTestId("cell"), { clientX: 10, clientY: 10 });
    expect(screen.getByText(BUBBLE)).toBeInTheDocument();

    fireEvent.mouseMove(screen.getByTestId("calendar-post-card"), { clientX: 12, clientY: 12 });
    expect(screen.queryByText(BUBBLE)).toBeNull();

    fireEvent.mouseMove(screen.getByTestId("cell"), { clientX: 10, clientY: 10 });
    fireEvent.mouseMove(screen.getByRole("button", { name: "more" }), { clientX: 14, clientY: 14 });
    expect(screen.queryByText(BUBBLE)).toBeNull();

    fireEvent.mouseMove(screen.getByTestId("cell"), { clientX: 10, clientY: 10 });
    fireEvent.mouseMove(screen.getByText("Preview caption"), { clientX: 16, clientY: 16 });
    expect(screen.queryByText(BUBBLE)).toBeNull();
  });

  test("not over a dialog portaled out of the cell (its events still bubble to the cell)", () => {
    renderWithProviders(<Cell active />);
    fireEvent.mouseMove(screen.getByTestId("cell"), { clientX: 10, clientY: 10 });
    expect(screen.getByText(BUBBLE)).toBeInTheDocument();

    fireEvent.mouseMove(screen.getByText("Delete permanently?"), { clientX: 20, clientY: 20 });
    expect(screen.queryByText(BUBBLE)).toBeNull();
    fireEvent.mouseEnter(screen.getByRole("dialog"), { clientX: 22, clientY: 22 });
    expect(screen.queryByText(BUBBLE)).toBeNull();
    fireEvent.pointerDown(screen.getByText("Delete permanently?"), { pointerType: "touch", clientX: 24, clientY: 24 });
    expect(screen.queryByText(BUBBLE)).toBeNull();
  });

  test("a bubble left when the cell went inactive does not come back", () => {
    const { rerender } = renderWithProviders(<Cell active />);
    fireEvent.mouseMove(screen.getByTestId("cell"), { clientX: 10, clientY: 10 });
    expect(screen.getByText(BUBBLE)).toBeInTheDocument();

    rerender(<Cell active={false} />);
    expect(screen.queryByText(BUBBLE)).toBeNull();
    rerender(<Cell active />);
    expect(screen.queryByText(BUBBLE)).toBeNull();
  });
});
