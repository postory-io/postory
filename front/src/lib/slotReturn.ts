import { isConnectKey, type ConnectKey } from "@/lib/connectablePlatforms";

/**
 * The `?buy-slot=` marker: "open the account-slot dialog on arrival". Its value
 * is the connect tile the slot is for (`buy-slot=threads`: after the buy, that
 * tile's connect drawer opens; `instagram_standalone` is Instagram's own-login
 * tile, not the via-Facebook one), or `1` for a bare slot (reactivation, or no
 * network picked). Channels and /welcome both read it — a credit top-up comes
 * back from the payment page with it, and cross-page CTAs hand off with it.
 */
export const BUY_SLOT_PARAM = "buy-slot";

/** No marker in the URL at all (distinct from a bare slot, which is `null`). */
export const NO_SLOT_RETURN = "absent";

/** A tile the slot is for; `null` a bare slot; `"absent"` no marker. */
export type SlotReturn = ConnectKey | null | typeof NO_SLOT_RETURN;

/** `<base>?buy-slot=<tile>`, or `<base>?buy-slot=1` for a bare slot (or an unknown tile). */
export function buySlotPath(base: string, platform?: string | null): string {
  const value = isConnectKey(platform) ? platform : "1";
  return `${base}${base.includes("?") ? "&" : "?"}${BUY_SLOT_PARAM}=${value}`;
}

/** Back to Channels with this network's slot dialog open (`?buy-slot=threads`; bare: `?buy-slot=1`). */
export function channelsReturnPath(platform?: string | null): string {
  return buySlotPath("/settings/channels", platform);
}

/** The marker in a query string: its tile, `null` for a bare slot (`1` or anything unknown), or `"absent"`. */
export function readSlotReturn(search: string): SlotReturn {
  const params = new URLSearchParams(search);
  if (!params.has(BUY_SLOT_PARAM)) return NO_SLOT_RETURN;
  const value = params.get(BUY_SLOT_PARAM);
  return isConnectKey(value) ? value : null;
}

/** Reads the marker off the address bar and drops it: one arrival, once. */
export function takeSlotReturn(): SlotReturn {
  const url = new URL(window.location.href);
  const slot = readSlotReturn(url.search);
  if (slot === NO_SLOT_RETURN) return slot;
  url.searchParams.delete(BUY_SLOT_PARAM);
  window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}`);
  return slot;
}
