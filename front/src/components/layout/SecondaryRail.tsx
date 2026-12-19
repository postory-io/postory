"use client";

import { createContext, useContext, useMemo, useState } from "react";
import { createPortal } from "react-dom";

/**
 * The shell's slot for a second column beside the page, inside the page card
 * under its bar (the chat panel on the agent's routes). `ShellFrame` renders the slot element first
 * in the card's body row — so DOM and tab order run rail → bar → column → page.
 * A page portals its column in with `<SecondaryRail>`, the same pattern as
 * `AppTopBar` → `TopBarFrame`: the column stays in the page's React tree (its
 * state, hooks, providers). The column sizes itself in the row; nothing is
 * portaled, nothing is reserved.
 */

interface SecondaryRailApi {
  target: HTMLElement | null;
}

const SecondaryRailContext = createContext<SecondaryRailApi | null>(null);

export interface SecondaryRailSlotState {
  /** Callback ref for the slot element. */
  setTarget: (el: HTMLElement | null) => void;
  /** The value for `SecondaryRailProvider`, around the page. */
  api: SecondaryRailApi;
}

/** The shell's side: owns the slot element. */
export function useSecondaryRailSlot(): SecondaryRailSlotState {
  const [target, setTarget] = useState<HTMLElement | null>(null);
  const api = useMemo(() => ({ target }), [target]);
  return { setTarget, api };
}

export const SecondaryRailProvider = SecondaryRailContext.Provider;

/** Portals `children` into the shell's slot. Outside the shell (a unit test, no shell) it renders nothing. */
export function SecondaryRail({ children }: { children: React.ReactNode }) {
  const api = useContext(SecondaryRailContext);
  if (!api?.target) return null;
  return createPortal(children, api.target);
}
