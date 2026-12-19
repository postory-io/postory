"use client";
import { createContext, useContext, useSyncExternalStore } from "react";
import type { CalendarPostItem } from "@/types/calendar";
import type { DropSlot } from "./dropTime";

export interface MoveTarget {
  slot: DropSlot;
  key: string;
  at: Date;
  past: boolean;
  /** The clocks skip this wall time on that day: refused like a past slot. */
  gap?: boolean;
}

/** A target a drop or Enter may not commit. */
export const refused = (t: MoveTarget) => t.past || !!t.gap;

export interface MoveSnapshot {
  /** The moving card's own key (one card can be on screen twice: a cell and its "+N"). */
  activeKey: string | null;
  item: CalendarPostItem | null;
  target: MoveTarget | null;
  mode: "pointer" | "keyboard" | null;
}

export const IDLE: MoveSnapshot = { activeKey: null, item: null, target: null, mode: null };

export const slotKey = (slot: DropSlot) => `${slot.date}|${slot.hour ?? "day"}`;

/** The live move, read by each slot and card for its own part only (no grid-wide re-render). */
export function createMoveStore() {
  let state = IDLE;
  const listeners = new Set<() => void>();
  return {
    get: () => state,
    set(next: MoveSnapshot) {
      state = next;
      listeners.forEach((l) => l());
    },
    subscribe(l: () => void) {
      listeners.add(l);
      return () => {
        listeners.delete(l);
      };
    },
  };
}
export type MoveStore = ReturnType<typeof createMoveStore>;

/**
 * The rows whose move or Undo is on its way to the server: one write per row
 * at a time, so a second move never builds on a time the server has not taken
 * (its Undo would name it). Such a card shows it is saving and does not move.
 */
export function createSavingStore() {
  const ids = new Set<string>();
  const listeners = new Set<() => void>();
  const changed = () => listeners.forEach((l) => l());
  return {
    has: (rowIds: string[]) => rowIds.some((id) => ids.has(id)),
    add(rowIds: string[]) {
      rowIds.forEach((id) => ids.add(id));
      changed();
    },
    remove(rowIds: string[]) {
      rowIds.forEach((id) => ids.delete(id));
      changed();
    },
    subscribe(l: () => void) {
      listeners.add(l);
      return () => {
        listeners.delete(l);
      };
    },
  };
}
export type SavingStore = ReturnType<typeof createSavingStore>;

export interface CalendarMoveApi {
  store: MoveStore;
  /** Rows with a write on its way: not draggable or reschedulable until it lands. */
  saving: SavingStore;
  move: (item: CalendarPostItem, at: Date) => Promise<boolean>;
  /** Space on a focused card: pick it up for the arrow keys, or say why it can't move. */
  pickUp: (item: CalendarPostItem, cardKey: string) => void;
  /** A drag just ended: the click the release fires is not an "open". */
  justDropped: () => boolean;
}

export const MoveContext = createContext<CalendarMoveApi | null>(null);

/** The calendar's move pipeline; null outside a calendar grid (a card in History, a test). */
export function useCalendarMoveApi(): CalendarMoveApi | null {
  return useContext(MoveContext);
}

const NO_STORE: MoveStore = createMoveStore();
const NO_SAVING: SavingStore = createSavingStore();

/** Whether a write of any of these rows is on its way. */
export function useIsSaving(rowIds: string[]): boolean {
  const saving = useContext(MoveContext)?.saving ?? NO_SAVING;
  const key = rowIds.join(" ");
  return useSyncExternalStore(saving.subscribe, () => saving.has(key ? key.split(" ") : []), () => false);
}

/** This slot's target while a card is over it, else null. */
export function useSlotTarget(key: string): MoveTarget | null {
  const store = useContext(MoveContext)?.store ?? NO_STORE;
  return useSyncExternalStore(
    store.subscribe,
    () => {
      const t = store.get().target;
      return t && t.key === key ? t : null;
    },
    () => null,
  );
}

/** Whether this card is the one moving. */
export function useIsMoving(cardKey: string): boolean {
  const store = useContext(MoveContext)?.store ?? NO_STORE;
  return useSyncExternalStore(store.subscribe, () => store.get().activeKey === cardKey, () => false);
}

/** Whether any card is moving (a peek never opens then). */
export function useAnyMoving(): boolean {
  const store = useContext(MoveContext)?.store ?? NO_STORE;
  return useSyncExternalStore(store.subscribe, () => store.get().mode !== null, () => false);
}
