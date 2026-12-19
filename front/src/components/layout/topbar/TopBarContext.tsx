"use client";

import { createContext, useCallback, useContext, useMemo, useState } from "react";

/**
 * The app top bar's shared state. The shell's `TopBarFrame` owns the bar
 * element; a page declares its part (title, back link, a phone's start) by
 * rendering `<AppTopBar>`, whose nodes are PORTALED into the frame — they stay
 * in the page's React tree, with the page's own state, hooks and providers.
 *
 * Only ids live in context state (which declaration is active). No ReactNode
 * ever goes in here, so a page re-rendering can never loop through the provider.
 */

interface TopBarApi {
  /** Callback ref for the element pages portal their content into. */
  setTarget: (el: HTMLElement | null) => void;
  register: (id: string) => void;
  unregister: (id: string) => void;
}

interface TopBarState {
  target: HTMLElement | null;
  /** The declaration that renders: the most recently mounted one. */
  activeId: string | null;
}

const TopBarApiContext = createContext<TopBarApi | null>(null);
const TopBarStateContext = createContext<TopBarState | null>(null);

export function TopBarProvider({ children }: { children: React.ReactNode }) {
  const [target, setTarget] = useState<HTMLElement | null>(null);
  const [ids, setIds] = useState<string[]>([]);

  const register = useCallback((id: string) => {
    setIds((prev) => (prev.includes(id) ? prev : [...prev, id]));
  }, []);

  const unregister = useCallback((id: string) => {
    setIds((prev) => prev.filter((entry) => entry !== id));
  }, []);

  const api = useMemo(() => ({ setTarget, register, unregister }), [register, unregister]);
  const activeId = ids.length > 0 ? ids[ids.length - 1] : null;
  const state = useMemo(() => ({ target, activeId }), [target, activeId]);

  return (
    <TopBarApiContext.Provider value={api}>
      <TopBarStateContext.Provider value={state}>{children}</TopBarStateContext.Provider>
    </TopBarApiContext.Provider>
  );
}

/** `null` outside the app shell (a unit test, a surface with no shell). */
export function useTopBarApi(): TopBarApi | null {
  return useContext(TopBarApiContext);
}

export function useTopBarState(): TopBarState | null {
  return useContext(TopBarStateContext);
}

/**
 * The shell shares the bar's height with panels that depend on it: 52px
 * plus the safe-area inset below md, 64px from md.
 */
export const TOP_BAR_HEIGHT_CLASS =
  "[--app-topbar-h:calc(3.25rem+env(safe-area-inset-top))] md:[--app-topbar-h:64px]";
