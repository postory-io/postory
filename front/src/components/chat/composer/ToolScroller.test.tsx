/** The composer's tools on one line: arrows only while something is behind an edge, never a Tab stop. */
import { fireEvent } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders, screen, userEvent } from "@/test/render";

import { ToolScroller } from "./ToolScroller";

/** jsdom lays nothing out: the scroller's sizes are given. */
function sizes({ room, content }: { room: number; content: number }) {
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(room);
  vi.spyOn(HTMLElement.prototype, "scrollWidth", "get").mockReturnValue(content);
}

const mount = () => {
  renderWithProviders(<ToolScroller><button type="button">Format</button><button type="button">Image</button></ToolScroller>);
  return screen.getByTestId("composer-tools").firstElementChild as HTMLElement;
};
const more = () => screen.queryByRole("button", { name: "Show more tools" });
const previous = () => screen.queryByRole("button", { name: "Show previous tools" });

afterEach(() => vi.restoreAllMocks());

describe("ToolScroller", () => {
  it("shows no arrow while everything fits", () => {
    sizes({ room: 600, content: 600 });
    const scroller = mount();
    expect(more()).toBeNull();
    expect(previous()).toBeNull();
    expect(scroller.style.maskImage).toBe("");
  });

  it("shows an arrow at the end with more behind it, and steps that way", async () => {
    sizes({ room: 300, content: 500 });
    const scroller = mount();
    const scrollBy = vi.fn();
    scroller.scrollBy = scrollBy;
    expect(previous()).toBeNull();
    await userEvent.click(more()!);
    expect(scrollBy).toHaveBeenCalledWith(expect.objectContaining({ left: 210 }));
    expect(more()).not.toHaveFocus();

    scroller.scrollLeft = 80;
    fireEvent.scroll(scroller);
    expect(more()).not.toBeNull();
    expect(previous()).not.toBeNull();
    scroller.scrollLeft = 200;
    fireEvent.scroll(scroller);
    expect(more()).toBeNull();
    expect(previous()).not.toBeNull();
  });

  it("is walked by Tab through the tools alone", async () => {
    sizes({ room: 300, content: 500 });
    mount();
    await userEvent.tab();
    expect(screen.getByRole("button", { name: "Format" })).toHaveFocus();
    await userEvent.tab();
    expect(screen.getByRole("button", { name: "Image" })).toHaveFocus();
    await userEvent.tab();
    expect(document.body).toHaveFocus();
  });

  it("scrolls by a vertical wheel until its end, then lets the page scroll", () => {
    sizes({ room: 300, content: 400 });
    const scroller = mount();
    expect(fireEvent.wheel(scroller, { deltaY: 500 })).toBe(false);
    expect(scroller.scrollLeft).toBe(100);
    expect(fireEvent.wheel(scroller, { deltaY: 500 })).toBe(true);
  });
});
