"use client";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import {
  DndContext,
  DragOverlay,
  MouseSensor,
  TouchSensor,
  useSensor,
  useSensors,
  type DragStartEvent,
  type Modifier,
} from "@dnd-kit/core";
import { format } from "date-fns";
import { useIntl } from "react-intl";
import { toast } from "sonner";
import type { CalendarPostItem } from "@/types/calendar";
import { CalendarPostCard } from "../cards/CalendarPostCard";
import { dropTime, moveBlock, slotOf, snapMinute, stepTime, type DropSlot } from "./dropTime";
import { moveBlockText, moveLabel } from "./moveLabel";

import {
  IDLE,
  MoveContext,
  createMoveStore,
  refused,
  slotKey,
  type CalendarMoveApi,
  type MoveStore,
  type MoveTarget,
  type SavingStore,
} from "./moveStore";

/** Says why a card cannot move: it went out, its reminder did, or it is frozen on approved copy. */
function useRefuse() {
  const intl = useIntl();
  return useCallback(
    (item: CalendarPostItem) => {
      toast(moveBlockText(moveBlock(item) ?? "published", intl));
    },
    [intl],
  );
}

function pointOf(e: Event | null): { x: number; y: number } | null {
  if (!e) return null;
  if ("touches" in e) {
    const t = (e as TouchEvent).touches[0] ?? (e as TouchEvent).changedTouches[0];
    return t ? { x: t.clientX, y: t.clientY } : null;
  }
  const m = e as MouseEvent;
  return typeof m.clientX === "number" ? { x: m.clientX, y: m.clientY } : null;
}

function slotElementAt(x: number, y: number): HTMLElement | null {
  for (const el of document.elementsFromPoint?.(x, y) ?? []) {
    if (el instanceof HTMLElement && el.dataset.testid === "calendar-slot") return el;
  }
  return null;
}

function slotElementFor(slot: DropSlot): HTMLElement | null {
  const hour = slot.hour === null ? "" : `[data-hour="${slot.hour}"]`;
  return document.querySelector<HTMLElement>(`[data-testid="calendar-slot"][data-date="${slot.date}"]${hour}`);
}

/** The lifted copy rides below-right of the pointer, so the ghost under the pointer stays readable. */
const BESIDE_POINTER: Modifier = ({ transform, activatorEvent, activeNodeRect, overlayNodeRect, windowRect }) => {
  const p = pointOf(activatorEvent);
  if (!p || !activeNodeRect) return transform;
  // Right of the pointer, kept on the screen (a phone's narrow column).
  const width = overlayNodeRect?.width ?? 0;
  let left = p.x + transform.x + 14;
  if (windowRect) left = Math.max(4, Math.min(left, windowRect.width - width - 4));
  return {
    ...transform,
    x: left - activeNodeRect.left,
    y: transform.y + p.y - activeNodeRect.top + 14,
  };
};

const sameTarget = (a: MoveTarget | null, b: MoveTarget | null) =>
  a === b || (!!a && !!b && a.key === b.key && a.past === b.past && a.at.getTime() === b.at.getTime());

/**
 * The calendar's drag-and-drop and keyboard move (dnd-kit for the pointer and
 * touch; the arrow keys step time, not pixels). A card picked up shows a small
 * lifted copy under the pointer and a ghost in the cell it would land in, with
 * the new time; a past cell refuses with a striped "Past". Week and Day take
 * the minute from the pointer within the hour, snapped to 15; Month keeps the
 * card's time of day. The grid scrolls at its edges while a card is held.
 */
export function CalendarMoveProvider({
  byDay,
  move,
  saving,
  onMovingChange,
  children,
}: {
  /** Month: a slot is a day, and a move keeps the card's time of day. */
  byDay: boolean;
  move: (item: CalendarPostItem, at: Date) => Promise<boolean>;
  /** The rows with a write on its way (`useCalendarMove`). */
  saving: SavingStore;
  /** Told when a card is picked up and put down (the host holds its refreshes meanwhile). */
  onMovingChange?: (moving: boolean) => void;
  children: ReactNode;
}) {
  const intl = useIntl();
  const refuse = useRefuse();
  const [store] = useState(createMoveStore);
  useEffect(() => {
    if (!onMovingChange) return;
    let moving = store.get().mode !== null;
    return store.subscribe(() => {
      const now = store.get().mode !== null;
      if (now === moving) return;
      moving = now;
      onMovingChange(now);
    });
  }, [store, onMovingChange]);
  const lastPoint = useRef<{ x: number; y: number } | null>(null);
  const droppedAt = useRef(0);
  const [announcement, setAnnouncement] = useState("");
  const sensors = useSensors(
    // A click stays a click: a drag starts past 6 px.
    useSensor(MouseSensor, { activationConstraint: { distance: 6 } }),
    // A touch scrolls the grid; a hold picks the card up.
    useSensor(TouchSensor, { activationConstraint: { delay: 250, tolerance: 8 } }),
  );

  const setTarget = useCallback(
    (target: MoveTarget | null) => {
      const s = store.get();
      if (sameTarget(s.target, target)) return;
      store.set({ ...s, target });
    },
    [store],
  );

  const pointerTarget = useCallback(() => {
    const s = store.get();
    const p = lastPoint.current;
    if (s.mode !== "pointer" || !s.item || !p) return;
    const el = slotElementAt(p.x, p.y);
    if (!el?.dataset.date) return setTarget(null);
    const hour = el.dataset.hour === undefined ? null : Number(el.dataset.hour);
    const rect = el.getBoundingClientRect();
    const slot = { date: el.dataset.date, hour };
    const { at, past, gap } = dropTime(slot, {
      minute: hour === null ? 0 : snapMinute(p.y - rect.top, rect.height),
      // The plan's time of day: a card whose first account went out is drawn a little later.
      keepTime: format(new Date(s.item.scheduledAt), "HH:mm:ss"),
      now: new Date(),
      // The card's own instant: an autumn repeated quarter keeps its occurrence.
      ref: new Date(s.item.scheduledAt),
    });
    setTarget({ slot, key: slotKey(slot), at, past, ...(gap ? { gap } : {}) });
  }, [store, setTarget]);

  // While a pointer drag runs, follow the pointer itself (and the grid
  // scrolling under it): the slot and minute come from where it really is.
  const [tracking, setTracking] = useState(false);
  useEffect(() => {
    if (!tracking) return;
    const onMove = (e: Event) => {
      const p = pointOf(e);
      if (!p) return;
      lastPoint.current = p;
      pointerTarget();
    };
    const onScroll = () => pointerTarget();
    window.addEventListener("mousemove", onMove, { passive: true });
    window.addEventListener("touchmove", onMove, { passive: true });
    document.addEventListener("scroll", onScroll, { capture: true, passive: true });
    return () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("touchmove", onMove);
      document.removeEventListener("scroll", onScroll, { capture: true });
    };
  }, [tracking, pointerTarget]);

  const end = useCallback(() => {
    store.set(IDLE);
    setTracking(false);
    lastPoint.current = null;
    droppedAt.current = Date.now();
  }, [store]);

  // The target the ghost showed is checked against the clock at the release
  // itself: a card held over a minute until it passed is refused, and says so
  // — never sent to a later time the user did not pick.
  const commit = useCallback(
    (item: CalendarPostItem, target: MoveTarget | null) => {
      if (!target || refused(target)) return;
      if (target.at.getTime() <= Date.now()) {
        toast(intl.formatMessage({ id: "calendar.move.just_passed", defaultMessage: "That time just passed" }));
        return;
      }
      if (target.at.getTime() === new Date(item.scheduledAt).getTime()) return;
      void move(item, target.at);
    },
    [move, intl],
  );

  const onDragStart = useCallback(
    (e: DragStartEvent) => {
      const item = e.active.data.current?.item as CalendarPostItem | undefined;
      if (!item) return;
      if (moveBlock(item)) {
        refuse(item);
        return;
      }
      lastPoint.current = pointOf(e.activatorEvent);
      store.set({ activeKey: String(e.active.id), item, target: null, mode: "pointer" });
      setTracking(true);
      pointerTarget();
    },
    [store, refuse, pointerTarget],
  );

  const onDragEnd = useCallback(
    () => {
      // The target the ghost shows, as the user picked it (commit checks the clock).
      const { item, target, mode } = store.get();
      end();
      if (mode === "pointer" && item) commit(item, target);
    },
    [store, end, commit],
  );

  // The keyboard move: arrows step the time, Enter (or Space) drops, Esc puts it back.
  const keyboardTarget = useCallback(
    (at: Date, gap = false): MoveTarget => {
      const slot = slotOf(at, byDay);
      return { slot, key: slotKey(slot), at, past: at.getTime() <= Date.now(), ...(gap ? { gap } : {}) };
    },
    [byDay],
  );
  const say = useCallback(
    (t: MoveTarget) =>
      setAnnouncement(
        t.gap
          ? intl.formatMessage({ id: "calendar.move.at_gap", defaultMessage: "{when} — the clocks skip this time" }, { when: moveLabel(t.at, intl) })
          : t.past
            ? intl.formatMessage({ id: "calendar.move.at_past", defaultMessage: "{when} — in the past" }, { when: moveLabel(t.at, intl) })
            : moveLabel(t.at, intl),
      ),
    [intl],
  );

  const [keyboard, setKeyboard] = useState(false);
  useEffect(() => {
    if (!keyboard) return;
    const onKey = (e: KeyboardEvent) => {
      const s = store.get();
      if (s.mode !== "keyboard" || !s.item || !s.target) return;
      if (e.key === "Escape" || e.key === "Tab") {
        if (e.key === "Escape") e.preventDefault();
        e.stopPropagation();
        end();
        setKeyboard(false);
        setAnnouncement(intl.formatMessage({ id: "calendar.move.cancelled", defaultMessage: "Move cancelled" }));
        return;
      }
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        e.stopPropagation();
        // Checked again by the clock now: the target may have gone by while held.
        const now = keyboardTarget(s.target.at, !!s.target.gap);
        if (refused(now)) {
          setTarget(now);
          say(now);
          return;
        }
        end();
        setKeyboard(false);
        commit(s.item, now);
        return;
      }
      const next = stepTime(s.target.at, e.key);
      if (!next) return;
      e.preventDefault();
      e.stopPropagation();
      const t = keyboardTarget(next.at, !!next.gap);
      setTarget(t);
      say(t);
      slotElementFor(t.slot)?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
    };
    document.addEventListener("keydown", onKey, true);
    return () => document.removeEventListener("keydown", onKey, true);
  }, [keyboard, store, end, commit, keyboardTarget, setTarget, say, intl]);

  const pickUp = useCallback(
    (item: CalendarPostItem, cardKey: string) => {
      if (moveBlock(item)) {
        refuse(item);
        return;
      }
      // Picked up where it is, to the minute and the instant (an autumn
      // repeated hour included): only an arrow moves it, onto the grid.
      const t = keyboardTarget(new Date(item.scheduledAt));
      store.set({ activeKey: cardKey, item, target: t, mode: "keyboard" });
      setKeyboard(true);
      setAnnouncement(
        intl.formatMessage(
          {
            id: "calendar.move.picked_up",
            defaultMessage: "Picked up, at {when}. Arrows move it 15 minutes or a day, Enter drops it, Esc cancels.",
          },
          { when: moveLabel(t.at, intl) },
        ),
      );
    },
    [refuse, keyboardTarget, store, intl],
  );

  const api = useMemo<CalendarMoveApi>(
    () => ({ store, saving, move, pickUp, justDropped: () => Date.now() - droppedAt.current < 400 }),
    [store, saving, move, pickUp],
  );

  return (
    <MoveContext.Provider value={api}>
      <DndContext
        sensors={sensors}
        onDragStart={onDragStart}
        onDragEnd={onDragEnd}
        onDragCancel={end}
        autoScroll={{ threshold: { x: 0.12, y: 0.15 }, acceleration: 14 }}
        // Our own live region says the time; dnd-kit's own would say pixels.
        accessibility={{
          announcements: NO_ANNOUNCEMENTS,
          screenReaderInstructions: {
            draggable: intl.formatMessage({
              id: "calendar.move.instructions",
              defaultMessage: "Press Space to move this post with the arrow keys, P to preview it, Enter to open it.",
            }),
          },
        }}
      >
        {children}
        <DragOverlay dropAnimation={null} modifiers={[BESIDE_POINTER]}>
          <MoveOverlay store={store} />
        </DragOverlay>
      </DndContext>
      <div aria-live="assertive" role="status" className="sr-only" data-testid="calendar-move-status">
        {announcement}
      </div>
    </MoveContext.Provider>
  );
}

const NO_ANNOUNCEMENTS = {
  onDragStart: () => undefined,
  onDragOver: () => undefined,
  onDragEnd: () => undefined,
  onDragCancel: () => undefined,
};

const noop = () => {};

/** The lifted small copy of the card under the pointer. */
function MoveOverlay({ store }: { store: MoveStore }) {
  const item = useSyncExternalStore(
    store.subscribe,
    () => (store.get().mode === "pointer" ? store.get().item : null),
    () => null,
  );
  if (!item) return null;
  return (
    <div data-testid="calendar-move-overlay" className="pointer-events-none w-56 max-w-[70vw] rotate-[1.5deg] rounded-lg shadow-card [&_[data-testid=card-actions-trigger]]:hidden">
      <CalendarPostCard item={item} layout="row" oneLine draggable={false} onClick={noop} />
    </div>
  );
}
