/**
 * `shouldPreventOverlayDismiss` guards every Dialog/Sheet that contains a Select or
 * DropdownMenu. Radix portals a popper to `document.body`, OUTSIDE the dialog node,
 * so picking an item in a select reads to the dialog as an "outside click" and the
 * whole sheet closes mid-edit — losing the user's draft.
 *
 * Two directions matter equally: it must return `true` for popper-related clicks,
 * and it must return `false` for a genuine outside click, or the dialog becomes
 * impossible to dismiss by clicking away.
 */
import { afterEach, describe, expect, test } from "vitest";

import { RADIX_POPPER_SELECTOR, shouldPreventOverlayDismiss } from "./radixPopper";

afterEach(() => {
  document.body.innerHTML = "";
});

/** Build an element from HTML and attach it to the document. */
function mount(html: string): HTMLElement {
  const host = document.createElement("div");
  host.innerHTML = html;
  const element = host.firstElementChild as HTMLElement;
  document.body.appendChild(element);
  return element;
}

/** Dispatch on `element` so `event.target` is real, and capture the Event. */
function interactOutsideOn(element: Element, detail?: { originalEvent?: { target: Element } }) {
  let captured: Event | null = null;
  element.addEventListener("interactOutside", (e) => {
    captured = e;
  });
  element.dispatchEvent(new CustomEvent("interactOutside", { detail }));
  return captured!;
}

describe("shouldPreventOverlayDismiss", () => {
  // The everyday case: clicking an option inside a portalled Select.
  test.each([
    '<div data-slot="select-content"><button id="opt">A</button></div>',
    '<div data-slot="dropdown-menu-content"><button id="opt">A</button></div>',
    '<div data-slot="popover-content"><button id="opt">A</button></div>',
    '<div data-radix-popper-content-wrapper><button id="opt">A</button></div>',
    '<div role="menu"><button id="opt">A</button></div>',
    '<div role="listbox"><button id="opt">A</button></div>',
  ])("a click inside %s does not dismiss the overlay", (html) => {
    const popper = mount(html);
    const option = popper.querySelector("#opt")!;

    expect(shouldPreventOverlayDismiss(interactOutsideOn(option))).toBe(true);
  });

  // The DETAIL target wins. Radix reports the real originating element in
  // `detail.originalEvent`, and it can differ from `event.target`.
  //
  // The popper here is deliberately DETACHED from the document, so the
  // presence-based fallback below cannot fire. If the detail target were ignored,
  // this would return false.
  test("detail.originalEvent.target is preferred over event.target", () => {
    const detachedPopper = document.createElement("div");
    detachedPopper.setAttribute("data-slot", "select-content");
    const inner = document.createElement("button");
    detachedPopper.appendChild(inner);

    const plain = mount('<div id="plain">nothing special</div>');
    expect(document.querySelector(RADIX_POPPER_SELECTOR)).toBeNull();

    const withDetail = interactOutsideOn(plain, { originalEvent: { target: inner } });
    expect(shouldPreventOverlayDismiss(withDetail)).toBe(true);

    // Same click without the detail: a genuine outside interaction.
    expect(shouldPreventOverlayDismiss(interactOutsideOn(plain))).toBe(false);
  });

  // P0. With no popper anywhere, clicking away MUST still close the sheet.
  test("a plain outside click with no popper present dismisses the overlay", () => {
    const plain = mount('<div id="plain">just the page</div>');

    expect(shouldPreventOverlayDismiss(interactOutsideOn(plain))).toBe(false);
  });

  // P0. Detection is by PRESENCE, not open state. Radix flips the popper to
  // data-state="closed" synchronously inside this very event but leaves the node in
  // the DOM through its exit animation; keying off the state would let the closing
  // click also dismiss the sheet underneath.
  test("a closing popper still blocks the dismiss while its node lingers", () => {
    mount('<div data-radix-popper-content-wrapper data-state="closed">fading out</div>');
    const plain = mount('<div id="plain">overlay</div>');

    expect(shouldPreventOverlayDismiss(interactOutsideOn(plain))).toBe(true);
  });

  // A media window stayed open on a click outside — a hovered button's tooltip was still shown.
  test("a tooltip still shown never blocks the dismiss", () => {
    mount('<div data-radix-popper-content-wrapper><div data-slot="tooltip-content" data-state="delayed-open">Download</div></div>');
    const plain = mount('<div id="plain">overlay</div>');

    expect(shouldPreventOverlayDismiss(interactOutsideOn(plain))).toBe(false);
  });

  // Retry on "Failed to delete media" opened "Discard post?" over the composer.
  test("a click on a message's own button never dismisses the window under it", () => {
    const toaster = mount('<ol data-sonner-toaster><li><button>Retry</button></li></ol>');
    const plain = mount('<div id="plain">overlay</div>');

    expect(shouldPreventOverlayDismiss(interactOutsideOn(toaster.querySelector("button")!))).toBe(true);
    expect(shouldPreventOverlayDismiss(interactOutsideOn(plain))).toBe(false);
  });

  test("the selector covers all six popper shapes", () => {
    expect(RADIX_POPPER_SELECTOR.split(",")).toHaveLength(6);
  });
});
