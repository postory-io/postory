/**
 * The chat's work column is as wide as the user drags it: from
 * its 480px up to 40% of the page card, the pick kept for the next chat.
 */
import { act, fireEvent, render, screen } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, describe, expect, it } from "vitest";

import {
  WORK_COLUMN_WIDTH_KEY,
  clampWorkColumnWidth,
  readWorkColumnWidth,
  useWorkColumnWidth,
} from "./useWorkColumnWidth";

afterEach(() => localStorage.clear());

describe("clampWorkColumnWidth", () => {
  it("never goes below 480", () => {
    expect(clampWorkColumnWidth(300, 2000)).toBe(480);
  });

  it("never goes past 40% of the card", () => {
    expect(clampWorkColumnWidth(1200, 2000)).toBe(800);
  });

  it("keeps a width in between", () => {
    expect(clampWorkColumnWidth(612, 2000)).toBe(612);
  });

  it("holds 480 in a card whose 40% is less", () => {
    expect(clampWorkColumnWidth(700, 1100)).toBe(480);
  });

  it("caps nothing while the card is unmeasured", () => {
    expect(clampWorkColumnWidth(900, 0)).toBe(900);
  });
});

describe("readWorkColumnWidth", () => {
  it("reads a stored width", () => {
    localStorage.setItem(WORK_COLUMN_WIDTH_KEY, "640");
    expect(readWorkColumnWidth()).toBe(640);
  });

  it.each(["", "wide", "200", "NaN"])("falls back to 480 for %j", (raw) => {
    localStorage.setItem(WORK_COLUMN_WIDTH_KEY, raw);
    expect(readWorkColumnWidth()).toBe(480);
  });
});

function Column({ card }: { card: number }) {
  const ref = useRef<HTMLDivElement>(null);
  const { width, max, handleProps } = useWorkColumnWidth(ref);
  return (
    <div
      data-testid="app-card"
      ref={(el) => {
        if (el) el.getBoundingClientRect = () => ({ width: card }) as DOMRect;
      }}
    >
      <div ref={ref} data-testid="column" data-width={width} data-max={max}>
        <div data-testid="handle" {...handleProps} />
      </div>
    </div>
  );
}

const shown = () => Number(screen.getByTestId("column").dataset.width);

describe("useWorkColumnWidth", () => {
  it("opens at the stored width, held to the card", () => {
    localStorage.setItem(WORK_COLUMN_WIDTH_KEY, "900");
    render(<Column card={2000} />);
    expect(shown()).toBe(800);
    expect(screen.getByTestId("column").dataset.max).toBe("800");
  });

  it("widens as its left edge is dragged left and keeps the pick on release", () => {
    render(<Column card={2000} />);
    const handle = screen.getByTestId("handle");
    act(() => {
      fireEvent.pointerDown(handle, { button: 0, clientX: 1500, pointerId: 1 });
      fireEvent.pointerMove(handle, { clientX: 1400, pointerId: 1 });
    });
    expect(shown()).toBe(580);
    expect(document.body.style.cursor).toBe("col-resize");
    act(() => {
      fireEvent.pointerMove(handle, { clientX: 500, pointerId: 1 });
      fireEvent.pointerUp(handle, { pointerId: 1 });
    });
    expect(shown()).toBe(800);
    expect(localStorage.getItem(WORK_COLUMN_WIDTH_KEY)).toBe("800");
    expect(document.body.style.cursor).toBe("");
  });

  it("keeps a stored pick the card caps when the handle is pressed without a move", () => {
    localStorage.setItem(WORK_COLUMN_WIDTH_KEY, "900");
    render(<Column card={2000} />);
    const handle = screen.getByTestId("handle");
    act(() => {
      fireEvent.pointerDown(handle, { button: 0, clientX: 1200, pointerId: 1 });
      fireEvent.pointerUp(handle, { pointerId: 1 });
    });
    expect(shown()).toBe(800);
    expect(localStorage.getItem(WORK_COLUMN_WIDTH_KEY)).toBe("900");
  });

  it("follows the first pointer alone", () => {
    render(<Column card={2000} />);
    const handle = screen.getByTestId("handle");
    act(() => {
      fireEvent.pointerDown(handle, { button: 0, clientX: 1500, pointerId: 1 });
      fireEvent.pointerDown(handle, { button: 0, clientX: 1000, pointerId: 2 });
      fireEvent.pointerMove(handle, { clientX: 900, pointerId: 2 });
      fireEvent.pointerUp(handle, { pointerId: 2 });
      fireEvent.pointerMove(handle, { clientX: 1400, pointerId: 1 });
    });
    expect(shown()).toBe(580);
    act(() => { fireEvent.pointerUp(handle, { pointerId: 1 }); });
    expect(localStorage.getItem(WORK_COLUMN_WIDTH_KEY)).toBe("580");
  });

  it("never narrows below 480 and forgets the pick there", () => {
    localStorage.setItem(WORK_COLUMN_WIDTH_KEY, "600");
    render(<Column card={2000} />);
    const handle = screen.getByTestId("handle");
    act(() => {
      fireEvent.pointerDown(handle, { button: 0, clientX: 1000, pointerId: 1 });
      fireEvent.pointerMove(handle, { clientX: 1400, pointerId: 1 });
      fireEvent.pointerUp(handle, { pointerId: 1 });
    });
    expect(shown()).toBe(480);
    expect(localStorage.getItem(WORK_COLUMN_WIDTH_KEY)).toBeNull();
  });

  it("moves by the arrow keys and goes back to 480 on a double click", () => {
    render(<Column card={2000} />);
    const handle = screen.getByTestId("handle");
    fireEvent.keyDown(handle, { key: "ArrowLeft" });
    expect(shown()).toBe(496);
    fireEvent.keyDown(handle, { key: "End" });
    expect(shown()).toBe(800);
    fireEvent.doubleClick(handle);
    expect(shown()).toBe(480);
    expect(localStorage.getItem(WORK_COLUMN_WIDTH_KEY)).toBeNull();
  });
});
