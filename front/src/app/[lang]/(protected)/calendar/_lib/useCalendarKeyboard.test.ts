/**
 * Calendar keyboard shortcuts are single, unmodified letters/digits on
 * `window`. That makes the *bail-out* conditions the whole safety story: typing
 * "2" into a dialog's number field must not silently
 * navigate the page out from under a half-written form.
 */
import { renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { useCalendarKeyboard } from "./useCalendarKeyboard";

function setup(overrides: Partial<Parameters<typeof useCalendarKeyboard>[0]> = {}) {
  const setView = vi.fn();
  const onToday = vi.fn();
  const args = { setView, onToday, ...overrides };
  const result = renderHook((props: typeof args) => useCalendarKeyboard(props), {
    initialProps: args,
  });
  return { setView: args.setView, onToday: args.onToday, ...result };
}

function press(key: string, init: KeyboardEventInit = {}, target: EventTarget = window) {
  const event = new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true, ...init });
  target.dispatchEvent(event);
  return event;
}

describe("useCalendarKeyboard — view shortcuts", () => {
  it.each([
    ["1", "day"],
    ["2", "week"],
    ["3", "month"],
    ["4", "posts"],
  ])("%s switches to the %s view (4: the list mode)", (key, view) => {
    const { setView } = setup();

    press(key);

    expect(setView).toHaveBeenCalledWith(view);
  });

  it("t is the Today button: the open view's period holding today, never a view of its own", () => {
    const { setView, onToday } = setup();

    press("t");

    expect(onToday).toHaveBeenCalledTimes(1);
    expect(setView).not.toHaveBeenCalled();
  });

  it("ignores a key with no shortcut instead of swallowing it", () => {
    const { setView } = setup();

    const event = press("q");

    expect(setView).not.toHaveBeenCalled();
    expect(event.defaultPrevented).toBe(false);
  });
});

describe("useCalendarKeyboard — bail-outs", () => {
  it.each(["INPUT", "TEXTAREA", "SELECT"])("stays silent while typing into a %s", (tag) => {
    const { setView } = setup();
    const el = document.createElement(tag);
    document.body.append(el);

    press("2", {}, el);

    expect(setView).not.toHaveBeenCalled();
    el.remove();
  });

  it("stays silent inside a contenteditable region", () => {
    const { setView } = setup();
    const el = document.createElement("div");
    el.contentEditable = "true";
    // jsdom does not derive isContentEditable from the attribute.
    Object.defineProperty(el, "isContentEditable", { value: true });
    document.body.append(el);

    press("2", {}, el);

    expect(setView).not.toHaveBeenCalled();
    el.remove();
  });

  it.each(["dialog", "alertdialog"])(
    'stays silent while an open Radix [role="%s"] is mounted anywhere',
    (role) => {
      const { setView } = setup();
      const modal = document.createElement("div");
      modal.setAttribute("role", role);
      modal.setAttribute("data-state", "open");
      document.body.append(modal);

      press("2");

      expect(setView).not.toHaveBeenCalled();
      modal.remove();
    },
  );

  it("still fires when a dialog is present but closed", () => {
    const { setView } = setup();
    const modal = document.createElement("div");
    modal.setAttribute("role", "dialog");
    modal.setAttribute("data-state", "closed");
    document.body.append(modal);

    press("2");

    expect(setView).toHaveBeenCalledWith("week");
    modal.remove();
  });

  it("stays silent when focus sits inside a dialog that never got data-state", () => {
    const { setView } = setup();
    const modal = document.createElement("div");
    modal.setAttribute("role", "dialog");
    const button = document.createElement("button");
    modal.append(button);
    document.body.append(modal);
    button.focus();

    press("2", {}, button);

    expect(setView).not.toHaveBeenCalled();
    modal.remove();
  });

  it.each([["metaKey"], ["ctrlKey"], ["altKey"]])(
    "leaves browser shortcuts alone when %s is held",
    (modifier) => {
      const { setView } = setup();

      press("2", { [modifier]: true });

      expect(setView).not.toHaveBeenCalled();
    },
  );
});

describe("useCalendarKeyboard — lifecycle", () => {
  it("removes its keydown listener on unmount so an unmounted calendar cannot navigate", () => {
    const { setView, unmount } = setup();

    unmount();
    press("2");

    expect(setView).not.toHaveBeenCalled();
  });
});
