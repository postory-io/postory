export const RADIX_POPPER_SELECTOR = [
  "[data-radix-popper-content-wrapper]",
  '[data-slot="dropdown-menu-content"]',
  '[data-slot="select-content"]',
  '[data-slot="popover-content"]',
  '[role="menu"]',
  '[role="listbox"]',
].join(",")

/**
 * True when a Radix Dialog/Sheet onInteractOutside event should NOT dismiss the
 * overlay, because it originates from — or was aimed at dismissing — a nested
 * Radix popper (DropdownMenu / Select / Popover).
 *
 * Both cases stem from the popper portaling to document.body, outside the
 * Dialog/Sheet DOM node:
 *
 *  1. The interaction target is inside a popper (clicking a menu/select item that
 *     lives in the portal → the Dialog sees it as an "outside" click).
 *
 *  2. A popper was open and this click dismissed it. A modal popper disables
 *     pointer-events on the parent content, so a click meant to close the popper
 *     lands on the Sheet's overlay and reads as an outside interaction. Radix
 *     flips the popper to data-state="closed" synchronously within this same
 *     event, but its node lingers in the DOM through the exit animation — so we
 *     detect the popper by PRESENCE, not by open state. The first click closes
 *     the popper; once its node is gone, a subsequent outside click dismisses the
 *     overlay normally. Escape is a separate path and is unaffected.
 *
 * A genuine outside click with no popper present dismisses the overlay as before.
 */
export function shouldPreventOverlayDismiss(event: Event): boolean {
  const detailTarget = (event as CustomEvent<{ originalEvent?: Event }>).detail
    ?.originalEvent?.target
  const target = (detailTarget ?? event.target) as Element | null
  // A message's own Retry or X is no click outside the window it is about.
  if (target instanceof Element && target.closest("[data-sonner-toaster]")) return true
  if (target instanceof Element && target.closest(RADIX_POPPER_SELECTOR)) {
    return !isTooltip(target.closest(RADIX_POPPER_SELECTOR) as Element)
  }
  if (typeof document === "undefined") return false
  return Array.from(document.querySelectorAll(RADIX_POPPER_SELECTOR)).some((popper) => !isTooltip(popper))
}

/**
 * A tooltip is a popper too, but no click is meant for it: one still shown (a hovered button's, a focused one's, or
 * one fading out) never keeps a window open. Media windows did not close on a click outside — the
 * last hovered button's tooltip was still in the page.
 */
function isTooltip(popper: Element): boolean {
  return popper.matches('[data-slot="tooltip-content"], [role="tooltip"]') ||
    popper.querySelector('[data-slot="tooltip-content"], [role="tooltip"]') != null
}
