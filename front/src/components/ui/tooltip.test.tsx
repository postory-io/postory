/**
 * Radix tooltips are hover/focus only — the trigger closes them on both
 * `pointerdown` and `click` — so before this every hint in the app was
 * unreadable on a phone. `Tooltip` now re-opens itself after those handlers run,
 * but only where the tap is free: a trigger that is an enabled control already
 * answers the tap with its own action and must stay silent.
 *
 * Radix mounts the content twice (visible + visually-hidden a11y copy), hence
 * `getAllByText` throughout.
 */
import type * as React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { Button } from "./button";
import { Hint, Tooltip, TooltipContent, TooltipTrigger } from "./tooltip";
import { hintOf } from "@/test/support/hint";

// `pointerType` only survives because test/setup.ts polyfills PointerEvent —
// without it jsdom drops it and every tap here would read as a mouse click.

function tap(el: Element, pointerType: "touch" | "mouse" = "touch") {
  fireEvent.pointerDown(el, { pointerType });
  fireEvent.pointerUp(el, { pointerType });
  fireEvent.click(el);
}

/** Nothing opens synchronously — the re-open lands a frame after the click. */
async function settle() {
  await new Promise((resolve) => setTimeout(resolve, 50));
}

const HINT = "Runs a Shield scan on a schedule";

function open() {
  return screen.queryAllByText(HINT);
}

describe("tap to open", () => {
  it("opens on tap and closes on the next tap", async () => {
    render(
      <Tooltip>
        <TooltipTrigger asChild>
          <span>Auto scan</span>
        </TooltipTrigger>
        <TooltipContent>{HINT}</TooltipContent>
      </Tooltip>,
    );
    const trigger = screen.getByText("Auto scan");

    tap(trigger);
    await waitFor(() => expect(open().length).toBeGreaterThan(0));

    tap(trigger);
    await waitFor(() => expect(open()).toHaveLength(0));
  });

  it("opens for a disabled control wrapped in a span", async () => {
    // The established pattern for tooltipping a dead control — Radix tooltips
    // don't fire on disabled elements, so a wrapper carries the trigger.
    render(
      <Tooltip>
        <TooltipTrigger asChild>
          <span>
            <button type="button" disabled>
              Enable
            </button>
          </span>
        </TooltipTrigger>
        <TooltipContent>{HINT}</TooltipContent>
      </Tooltip>,
    );

    tap(screen.getByText("Enable").parentElement!);
    await waitFor(() => expect(open().length).toBeGreaterThan(0));
  });

  it("stays shut on an enabled button, whose own click still fires once", async () => {
    const onClick = vi.fn();
    render(
      <Tooltip>
        <TooltipTrigger asChild>
          <button type="button" onClick={onClick}>
            Delete
          </button>
        </TooltipTrigger>
        <TooltipContent>{HINT}</TooltipContent>
      </Tooltip>,
    );

    tap(screen.getByRole("button", { name: "Delete" }));
    await settle();

    expect(open()).toHaveLength(0);
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it("stays shut on an enabled button inside a span trigger, whose own click still fires once", async () => {
    // `<TooltipTrigger asChild><span><Button/></span>` — the span is
    // no control, the button in it is, so the tap is the button's.
    const onClick = vi.fn();
    render(
      <Tooltip>
        <TooltipTrigger asChild>
          <span>
            <button type="button" onClick={onClick}>Make a thread</button>
          </span>
        </TooltipTrigger>
        <TooltipContent>{HINT}</TooltipContent>
      </Tooltip>,
    );
    tap(screen.getByRole("button", { name: "Make a thread" }));
    await settle();
    expect(open()).toHaveLength(0);
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it("stays shut on an icon span inside an enabled button, whose click still fires once", async () => {
    // Home composer "Image settings": the trigger is the icon inside the button.
    const onClick = vi.fn();
    render(
      <button type="button" onClick={onClick} aria-label="Image settings">
        <Tooltip>
          <TooltipTrigger asChild>
            <span data-testid="icon">i</span>
          </TooltipTrigger>
          <TooltipContent>{HINT}</TooltipContent>
        </Tooltip>
      </button>,
    );
    tap(screen.getByTestId("icon"));
    await settle();
    expect(open()).toHaveLength(0);
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it("opens on an info-only button — no handler, so the bubble is its job", async () => {
    // A "?" / "i" whose tap answered with nothing on a phone (
    // dead and rage taps on the cost "?") until each site forced `tapToOpen`.
    render(
      <Tooltip>
        <TooltipTrigger asChild>
          <button type="button" aria-label="Details">
            ?
          </button>
        </TooltipTrigger>
        <TooltipContent>{HINT}</TooltipContent>
      </Tooltip>,
    );
    const trigger = screen.getByRole("button", { name: "Details" });

    tap(trigger);
    await waitFor(() => expect(open().length).toBeGreaterThan(0));

    tap(trigger);
    await waitFor(() => expect(open()).toHaveLength(0));
  });

  it("opens on the shared Button with no handler", async () => {
    render(
      <Tooltip>
        <TooltipTrigger asChild>
          <Button variant="ghost" size="icon-xs" aria-label="Details">
            ?
          </Button>
        </TooltipTrigger>
        <TooltipContent>{HINT}</TooltipContent>
      </Tooltip>,
    );

    tap(screen.getByRole("button", { name: "Details" }));
    await waitFor(() => expect(open().length).toBeGreaterThan(0));
  });

  it("stays shut on a handler-less button that submits its form, which submits once", async () => {
    // No `type` inside a form means type="submit": the tap already does something.
    const onSubmit = vi.fn((event: React.FormEvent) => event.preventDefault());
    render(
      <form onSubmit={onSubmit}>
        <Tooltip>
          <TooltipTrigger asChild>
            <button>Save</button>
          </TooltipTrigger>
          <TooltipContent>{HINT}</TooltipContent>
        </Tooltip>
      </form>,
    );

    tap(screen.getByRole("button", { name: "Save" }));
    await settle();

    expect(open()).toHaveLength(0);
    expect(onSubmit).toHaveBeenCalledTimes(1);
  });

  it("opens on an aria-disabled button — that tap does nothing else", async () => {
    // `aria-disabled` is how the app marks a control that renders enabled but
    // does nothing, so the tap is free and the tooltip is the only explanation.
    render(
      <Tooltip>
        <TooltipTrigger asChild>
          <button type="button" aria-disabled="true">
            Coming soon
          </button>
        </TooltipTrigger>
        <TooltipContent>{HINT}</TooltipContent>
      </Tooltip>,
    );

    tap(screen.getByRole("button", { name: "Coming soon" }));
    await waitFor(() => expect(open().length).toBeGreaterThan(0));
  });

  it("ignores a mouse click — hover keeps owning the desktop path", async () => {
    render(
      <Tooltip>
        <TooltipTrigger asChild>
          <span>Auto scan</span>
        </TooltipTrigger>
        <TooltipContent>{HINT}</TooltipContent>
      </Tooltip>,
    );

    tap(screen.getByText("Auto scan"), "mouse");
    await settle();

    expect(open()).toHaveLength(0);
  });
});

describe("tapToOpen override", () => {
  it("false keeps a plain trigger shut (the trigger sits in a clickable card)", async () => {
    render(
      <Tooltip tapToOpen={false}>
        <TooltipTrigger asChild>
          <span>Notes</span>
        </TooltipTrigger>
        <TooltipContent>{HINT}</TooltipContent>
      </Tooltip>,
    );

    tap(screen.getByText("Notes"));
    await settle();

    expect(open()).toHaveLength(0);
  });

  it("true forces it on for an enabled button", async () => {
    render(
      <Tooltip tapToOpen>
        <TooltipTrigger asChild>
          <button type="button">Info</button>
        </TooltipTrigger>
        <TooltipContent>{HINT}</TooltipContent>
      </Tooltip>,
    );

    tap(screen.getByRole("button", { name: "Info" }));
    await waitFor(() => expect(open().length).toBeGreaterThan(0));
  });
});

describe("consumer-controlled open", () => {
  it("never overrides a controlled `open`", async () => {
    render(
      <Tooltip open={false}>
        <TooltipTrigger asChild>
          <span>Auto scan</span>
        </TooltipTrigger>
        <TooltipContent>{HINT}</TooltipContent>
      </Tooltip>,
    );

    tap(screen.getByText("Auto scan"));
    await settle();

    expect(open()).toHaveLength(0);
  });

  it("treats `undefined` as uncontrolled, not as closed", async () => {
    // SessionPostCard passes `open={dropdownOpen ? false : undefined}` — the
    // undefined half has to keep behaving like a normal tooltip.
    const { rerender } = render(
      <Tooltip open={false}>
        <TooltipTrigger asChild>
          <span>Auto scan</span>
        </TooltipTrigger>
        <TooltipContent>{HINT}</TooltipContent>
      </Tooltip>,
    );
    rerender(
      <Tooltip open={undefined}>
        <TooltipTrigger asChild>
          <span>Auto scan</span>
        </TooltipTrigger>
        <TooltipContent>{HINT}</TooltipContent>
      </Tooltip>,
    );

    tap(screen.getByText("Auto scan"));
    await waitFor(() => expect(open().length).toBeGreaterThan(0));
  });
});

describe("Hint", () => {
  it("stays shut when there is nothing to say", () => {
    render(
      <Hint content={null}>
        <span data-testid="plain">Auto scan</span>
      </Hint>,
    );
    expect(hintOf(screen.getByTestId("plain"))).toBeNull();
    expect(screen.getByTestId("plain")).not.toHaveAttribute("data-slot");
    fireEvent.click(screen.getByTestId("plain"));
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("opens on focus and hover, and stays shut on a tap of an enabled control, whose click still fires", async () => {
    const onClick = vi.fn();
    render(
      <Hint content={HINT}>
        <button type="button" onClick={onClick}>Connect X</button>
      </Hint>,
    );
    const button = screen.getByRole("button", { name: "Connect X" });
    expect(hintOf(button)).toBe(HINT);

    tap(button);
    await settle();
    expect(open()).toHaveLength(0);
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it("wraps a disabled control in a focusable span that carries the reason, on a tap too", async () => {
    render(
      <Hint content={HINT}>
        <button type="button" disabled>Publish</button>
      </Hint>,
    );
    const button = screen.getByRole("button", { name: "Publish" });
    const wrapper = button.parentElement!;
    expect(wrapper.tagName).toBe("SPAN");
    expect(wrapper).toHaveAttribute("tabindex", "0");
    expect(button).toHaveClass("pointer-events-none");
    expect(hintOf(button)).toBe(HINT);

    tap(wrapper);
    await waitFor(() => expect(open().length).toBeGreaterThan(0));
  });

  it("clipped: opens only while the text is cut off", () => {
    render(
      <Hint content={HINT} clipped>
        <span data-testid="name" className="truncate">{HINT}</span>
      </Hint>,
    );
    const name = screen.getByTestId("name");
    // jsdom lays nothing out: the text fits until the sizes say otherwise.
    expect(hintOf(name)).toBeNull();

    Object.defineProperty(name, "scrollWidth", { configurable: true, value: 300 });
    Object.defineProperty(name, "clientWidth", { configurable: true, value: 120 });
    expect(hintOf(name)).toBe(HINT);
  });

  it("keeps the same control when it turns disabled and back, and a tap on it enabled stays shut", async () => {
    const onClick = vi.fn();
    const view = render(
      <Hint content="Write your post first">
        <button type="button" disabled={false} onClick={onClick}>Schedule</button>
      </Hint>,
    );
    const button = screen.getByRole("button", { name: "Schedule" });
    tap(button);
    await settle();
    expect(open()).toHaveLength(0);
    expect(onClick).toHaveBeenCalledTimes(1);
    view.rerender(
      <Hint content="Write your post first">
        <button type="button" disabled onClick={onClick}>Schedule</button>
      </Hint>,
    );
    expect(screen.getByRole("button", { name: "Schedule" })).toBe(button);
    expect(button).toBeDisabled();
    expect(hintOf(button)).toBe("Write your post first");
  });

  it("a hint inside another hint's trigger shows alone; the outer one shows elsewhere", () => {
    render(
      <Hint content="Failed · posting limit">
        <div data-testid="row">
          <span data-testid="time">9:00</span>
          <Hint content="Made by n8n">
            <span data-testid="glyph">n8n</span>
          </Hint>
        </div>
      </Hint>,
    );
    expect(hintOf(screen.getByTestId("glyph"))).toBe("Made by n8n");
    expect(hintOf(screen.getByTestId("time"))).toBe("Failed · posting limit");
  });

  it("an inner clipped hint with nothing cut off leaves the outer one to show", () => {
    render(
      <Hint content="Failed · posting limit">
        <div>
          <Hint content="Launch" clipped>
            <span data-testid="label">Launch</span>
          </Hint>
        </div>
      </Hint>,
    );
    expect(hintOf(screen.getByTestId("label"))).toBe("Failed · posting limit");
  });
});

describe("focus", () => {
  it("opens on a keyboard focus, never on one a pointer led to (a menu handing focus back as it closes)", async () => {
    render(
      <Tooltip>
        <TooltipTrigger asChild>
          <button type="button">Attach photos</button>
        </TooltipTrigger>
        <TooltipContent>{HINT}</TooltipContent>
      </Tooltip>,
    );
    const trigger = screen.getByRole("button", { name: "Attach photos" });
    // A click on a menu item elsewhere, then the menu returns focus here.
    fireEvent.pointerDown(document.body, { pointerType: "mouse" });
    fireEvent.focus(trigger);
    await settle();
    expect(open()).toHaveLength(0);
    fireEvent.blur(trigger);

    fireEvent.keyDown(document.body, { key: "Tab" });
    fireEvent.focus(trigger);
    await waitFor(() => expect(open().length).toBeGreaterThan(0));
  });
});
