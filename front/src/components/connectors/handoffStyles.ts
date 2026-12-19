/**
 * Button height: 44 px touch targets below `sm`, the `sm` size's 32 px above.
 * `h-11` replaces the size's `h-8` through tailwind-merge; `sm:h-8` restores it.
 */
export const PANEL_BUTTON = "h-11 sm:h-8";

/**
 * `PANEL_BUTTON` for a label that can outgrow a phone's panel (uk at 360 px
 * clipped "…"): below `sm` the button takes the
 * row and its label wraps, at least 44 px tall; from `sm` exactly
 * `PANEL_BUTTON` (32 px, content width, one line).
 */
export const PANEL_BUTTON_WRAP =
  "h-auto min-h-11 w-full whitespace-normal py-2 text-center sm:h-8 sm:min-h-0 sm:w-auto sm:whitespace-nowrap sm:py-0";

/**
 * Product analytics: `ph-no-capture` keeps an element out of autocapture's elements chain
 * (which records an anchor's `href`) and
 * blocks it in session replay. Carried by every element whose `href` or
 * `value` is a live authorize URL — its `state` and `code_challenge` are secrets —
 * or the one-time sign-in link of the secure browser handoff (its QR code too).
 */
export const NO_CAPTURE = "ph-no-capture";
