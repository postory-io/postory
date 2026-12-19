"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

import { safeLocalStorage } from "@/lib/safeStorage";

export const OPEN_DELAY_MS = 120;
export const CLOSE_DELAY_MS = 280;
/** Pinning holds from Tailwind's `lg`; below it a pinned panel shows collapsed and still peeks. */
const WIDE_QUERY = "(min-width: 1024px)";

/** How a peek opened decides what closes it: a mouse leaving, focus leaving, or a tap outside. */
type OpenedBy = "hover" | "focus" | "tap";
/** A layer (a row's menu or dialog) holds the peek against everything; a soft hold (the search) only against the mouse leaving. */
export type PanelLockKind = "layer" | "soft";
/** What the panel's one toggle does now: open (a peek on touch, else a pin), pin the open peek, or collapse. */
export type ToggleAction = "expand" | "pin" | "collapse";

export interface SidePanelOptions {
  /** Open pinned until the user collapses it (Calendar, Analytics, Media: the list is the page's navigation). */
  defaultPinned?: boolean;
  /** An older build's key whose meaning does not carry over: dropped on first read. */
  legacyKey?: string;
}

/** The stored pin: "1" pinned, "0" collapsed by the user (only where the default is pinned); absent → the default. */
function readPinned(storageKey: string, defaultPinned: boolean, legacyKey?: string): boolean {
  if (legacyKey && safeLocalStorage.getItem(legacyKey) !== null) safeLocalStorage.removeItem(legacyKey);
  const stored = safeLocalStorage.getItem(storageKey);
  return stored === "1" ? true : stored === "0" ? false : defaultPinned;
}

function readWide(): boolean {
  return typeof window !== "undefined" && window.matchMedia?.(WIDE_QUERY).matches === true;
}

/**
 * A side panel's open state (`SidePanel`: Chats, Calendar's Channels,
 * Analytics, Media's Folders — each its own `storageKey`). Collapsed by
 * default (one button), or pinned with `defaultPinned`; a mouse
 * resting on it peeks the full panel over the page (open after 120 ms, close
 * 280 ms after it leaves); a click pins it open, remembered across visits. Keyboard focus
 * entering opens the peek and Escape closes it; on touch a tap on the toggle
 * opens it and a tap outside closes it.
 *
 * A row's menu or dialog portals outside the panel (and a modal menu stops
 * pointer events on the body), so while one is open it holds the peek with a
 * lock; the search holds it against the mouse leaving. When the last lock
 * drops and the pointer (or, for a keyboard peek, focus) is already outside,
 * the close is armed again.
 *
 * Read in the state initializers: the shell renders its pages only after auth
 * resolves on the client, so there is no server markup to mismatch, and the
 * first paint is already the remembered width — nothing animates in.
 */
export function useSidePanelState(storageKey: string, { defaultPinned = false, legacyKey }: SidePanelOptions = {}) {
  const [pinned, setPinned] = useState(() => readPinned(storageKey, defaultPinned, legacyKey));
  const [wide, setWide] = useState(readWide);
  const [peek, setPeek] = useState(false);
  /** The phone's Sheet (below md), opened from the bar. */
  const [sheetOpen, setSheetOpen] = useState(false);
  const [element, setElement] = useState<HTMLElement | null>(null);
  const toggleRef = useRef<HTMLButtonElement | null>(null);

  const pinnedOpen = pinned && wide;
  // A pin with room supersedes a peek (a resize into lg mid-peek).
  const peekShown = peek && !pinnedOpen;
  const expanded = peekShown || pinnedOpen;
  const toggleAction: ToggleAction = wide
    ? pinned ? "collapse" : peek ? "pin" : "expand"
    : peek ? "collapse" : "expand";

  // What the stable callbacks and native listeners below read.
  const live = useRef({ peek, pinnedOpen, wide, pinned, element });
  useLayoutEffect(() => {
    live.current = { peek, pinnedOpen, wide, pinned, element };
  });
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const locks = useRef({ layer: 0, soft: 0 });
  const openedBy = useRef<OpenedBy | null>(null);
  const pointerInside = useRef(false);
  /** A press is under way: the focus it moves is not a keyboard entering. */
  const pressing = useRef(false);
  const lastPointerType = useRef<string | null>(null);

  const clearTimer = useCallback(() => {
    if (timer.current !== null) clearTimeout(timer.current);
    timer.current = null;
  }, []);

  const closePeek = useCallback(() => {
    clearTimer();
    openedBy.current = null;
    live.current.peek = false;
    setPeek(false);
  }, [clearTimer]);

  const openPeek = useCallback((by: OpenedBy) => {
    clearTimer();
    if (live.current.pinnedOpen) return;
    openedBy.current = by;
    live.current.peek = true;
    setPeek(true);
  }, [clearTimer]);

  const scheduleClose = useCallback(() => {
    clearTimer();
    timer.current = setTimeout(closePeek, CLOSE_DELAY_MS);
  }, [clearTimer, closePeek]);

  const focusInside = () => {
    const el = live.current.element;
    return !!el && el.contains(document.activeElement);
  };

  const lock = useCallback((kind: PanelLockKind = "layer") => {
    locks.current[kind] += 1;
    clearTimer();
  }, [clearTimer]);

  const unlock = useCallback((kind: PanelLockKind = "layer") => {
    locks.current[kind] = Math.max(0, locks.current[kind] - 1);
    if (locks.current.layer > 0 || locks.current.soft > 0 || !live.current.peek) return;
    if (openedBy.current === "hover" && !pointerInside.current) scheduleClose();
    if (openedBy.current === "focus" && !focusInside()) scheduleClose();
  }, [scheduleClose]);

  const persistPinned = useCallback((next: boolean) => {
    setPinned(next);
    if (next) safeLocalStorage.setItem(storageKey, "1");
    else if (defaultPinned) safeLocalStorage.setItem(storageKey, "0");
    else safeLocalStorage.removeItem(storageKey);
  }, [storageKey, defaultPinned]);

  /** The toggle's click: the pointer that pressed it decides between a peek (touch) and a pin (mouse, keyboard). */
  const onToggleClick = useCallback(() => {
    const pointer = lastPointerType.current;
    lastPointerType.current = null;
    const { wide: isWide, pinned: isPinned, peek: isPeek } = live.current;
    const by: OpenedBy = pointer === "mouse" ? "hover" : pointer ? "tap" : "focus";
    if (!isWide) {
      if (isPeek) closePeek();
      else openPeek(by);
      return;
    }
    if (isPinned) {
      persistPinned(false);
      closePeek();
      return;
    }
    if (isPeek || by !== "tap") {
      closePeek();
      persistPinned(true);
      return;
    }
    openPeek("tap");
  }, [closePeek, openPeek, persistPinned]);

  // A breakpoint change moves pinning in or out.
  useEffect(() => {
    const mql = window.matchMedia?.(WIDE_QUERY);
    if (!mql) return;
    const onChange = () => {
      setWide(mql.matches);
      // A stored pin taking room ends the peek it would otherwise sit under.
      if (mql.matches && live.current.pinned) closePeek();
    };
    mql.addEventListener?.("change", onChange);
    return () => mql.removeEventListener?.("change", onChange);
  }, [closePeek]);

  // Native listeners: a React handler would treat a portaled menu as inside the
  // panel (React bubbles through portals); the DOM tells where the pointer and
  // focus really are.
  useEffect(() => {
    if (!element) return;
    const onPointerEnter = (event: PointerEvent) => {
      if (event.pointerType !== "mouse") return;
      pointerInside.current = true;
      if (live.current.peek) {
        if (openedBy.current === "hover") clearTimer();
        return;
      }
      if (live.current.pinnedOpen) return;
      clearTimer();
      timer.current = setTimeout(() => openPeek("hover"), OPEN_DELAY_MS);
    };
    const onPointerLeave = (event: PointerEvent) => {
      if (event.pointerType !== "mouse") return;
      pointerInside.current = false;
      if (!live.current.peek) return clearTimer();
      if (openedBy.current !== "hover") return;
      if (locks.current.layer > 0 || locks.current.soft > 0) return;
      scheduleClose();
    };
    const onPointerDown = (event: PointerEvent) => {
      lastPointerType.current = event.pointerType || "mouse";
      pressing.current = true;
      setTimeout(() => {
        pressing.current = false;
      }, 0);
    };
    const onFocusIn = (event: FocusEvent) => {
      if (pressing.current) return;
      const from = event.relatedTarget as Node | null;
      if (from && element.contains(from)) return;
      if (live.current.peek) {
        if (openedBy.current === "focus") clearTimer();
        return;
      }
      openPeek("focus");
    };
    const onFocusOut = (event: FocusEvent) => {
      const to = event.relatedTarget as Node | null;
      if (to && element.contains(to)) return;
      if (!live.current.peek || openedBy.current !== "focus" || locks.current.layer > 0) return;
      scheduleClose();
    };
    const onKeyDown = (event: KeyboardEvent) => {
      // A key press after a click: the next toggle click is the keyboard's.
      lastPointerType.current = null;
      if (event.key !== "Escape" || !live.current.peek) return;
      event.preventDefault();
      closePeek();
      toggleRef.current?.focus();
    };
    const onDocumentPointerDown = (event: PointerEvent) => {
      if (!live.current.peek || locks.current.layer > 0) return;
      if (element.contains(event.target as Node)) return;
      closePeek();
    };
    element.addEventListener("pointerenter", onPointerEnter);
    element.addEventListener("pointerleave", onPointerLeave);
    element.addEventListener("pointerdown", onPointerDown, true);
    element.addEventListener("focusin", onFocusIn);
    element.addEventListener("focusout", onFocusOut);
    element.addEventListener("keydown", onKeyDown);
    document.addEventListener("pointerdown", onDocumentPointerDown, true);
    return () => {
      element.removeEventListener("pointerenter", onPointerEnter);
      element.removeEventListener("pointerleave", onPointerLeave);
      element.removeEventListener("pointerdown", onPointerDown, true);
      element.removeEventListener("focusin", onFocusIn);
      element.removeEventListener("focusout", onFocusOut);
      element.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("pointerdown", onDocumentPointerDown, true);
    };
  }, [element, clearTimer, openPeek, closePeek, scheduleClose]);

  useEffect(() => clearTimer, [clearTimer]);

  return {
    /** Remembered pin; open only from lg (`pinnedOpen`). */
    pinned,
    pinnedOpen,
    peek: peekShown,
    /** The full list shows: a peek, or a pin with room for it. */
    expanded,
    toggleAction,
    /** Callback ref for the element hover and focus are measured on (the panel's card). */
    ref: setElement,
    toggleRef,
    onToggleClick,
    closePeek,
    lock,
    unlock,
    sheetOpen,
    setSheetOpen,
  };
}

export type SidePanelState = ReturnType<typeof useSidePanelState>;
