"use client";
import { useEffect, useState, type FormEvent } from "react";
import { format } from "date-fns";
import { ListOrdered } from "lucide-react";
import { useIntl } from "react-intl";
import { nextValidSlot } from "@/components/post/scheduleTime";
import { DateField, TimeField } from "@/components/ui/date-time-field";
import { useClientNow } from "@/hooks/useClientNow";
import { cn } from "@/lib/utils";
import type { CalendarPostItem } from "@/types/calendar";
import { nextFreeSlot, slotStillFree } from "../queueSlots";
import { moveLabel } from "./moveLabel";
import { wallInstant } from "./dropTime";

/**
 * The fields' instant; `gap` when the clocks skip that time on that day. An
 * autumn wall time that happens twice is the occurrence on `ref`'s side of the
 * change — the instant the fields were set from — so the second 02:30 stays
 * the second, never the first an hour earlier.
 */
function parse(date: string, time: string, ref: Date): { at: Date | null; gap: boolean } {
  const [y, m, d] = date.split("-").map(Number);
  const [hh, mm] = time.split(":").map(Number);
  if (![y, m, d, hh, mm].every(Number.isFinite)) return { at: null, gap: false };
  const at = wallInstant(date, hh, mm, ref);
  return at ? { at, gap: false } : { at: null, gap: true };
}

/** What the form moves: a calendar card, or the posts list card's pending rows (its time, their accounts). */
export type RescheduleItem = Pick<CalendarPostItem, "scheduledAt" | "socialConnectionId"> & {
  rows?: Pick<CalendarPostItem, "socialConnectionId">[];
};

/** The card's one account, or null for a card on several. */
function soleAccount(item: RescheduleItem): string | null {
  const accounts = [...new Set((item.rows ?? [item]).map((r) => r.socialConnectionId).filter(Boolean))];
  return accounts.length === 1 ? accounts[0] : null;
}

/**
 * The account's next free posting slot after now (its slots API's
 * `upcoming`), read as the form opens — never an answer cached from before a
 * move took it; null while read, with none, or for a card on several accounts.
 */
function useNextQueueSlot(connectionId: string | null): [Date | null, (next: Date | null) => void] {
  const [next, setNext] = useState<Date | null>(null);
  useEffect(() => {
    if (!connectionId) return;
    let live = true;
    void nextFreeSlot(connectionId).then((at) => {
      if (live) setNext(at);
    });
    return () => {
      live = false;
    };
  }, [connectionId]);
  return [connectionId ? next : null, setNext];
}

/**
 * "Reschedule…" on a card: a date and a time, then the same move a drag makes
 * (the card jumps, Undo for six seconds) — no composer. Starts at the post's
 * own time, or the next valid slot when that has gone by.
 */
export function QuickReschedule({
  item,
  onMove,
  onClose,
}: {
  item: RescheduleItem;
  onMove: (at: Date) => Promise<boolean>;
  onClose: () => void;
}) {
  const intl = useIntl();
  const [start] = useState(() => {
    const own = new Date(item.scheduledAt);
    return own.getTime() > Date.now() ? own : nextValidSlot();
  });
  const [date, setDate] = useState(format(start, "yyyy-MM-dd"));
  const [time, setTime] = useState(format(start, "HH:mm"));
  const [busy, setBusy] = useState(false);
  const now = useClientNow();
  const connectionId = soleAccount(item);
  const [queueSlot, setQueueSlot] = useNextQueueSlot(connectionId);
  // The instant the fields were last set from (the post's own time, a queue
  // slot): what a repeated autumn hour resolves to.
  const [ref, setRef] = useState(start);
  // The queue slot the fields were set from: checked again as the form saves.
  const [picked, setPicked] = useState<Date | null>(null);
  const [taken, setTaken] = useState(false);
  const { at, gap } = parse(date, time, ref);
  const past = !!at && !!now && at.getTime() <= now.getTime();
  const same = !!at && at.getTime() === new Date(item.scheduledAt).getTime();

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!at || past || same || busy || at.getTime() <= Date.now()) return;
    setBusy(true);
    // "Next queue slot" still showing: save on it only while it is still free
    // (a move since the form opened may have taken it) — never another time in
    // its place; the form stays open with the account's next one offered.
    if (picked && connectionId && at.getTime() === picked.getTime() && !(await slotStillFree(connectionId, picked))) {
      setBusy(false);
      setTaken(true);
      setPicked(null);
      setQueueSlot(await nextFreeSlot(connectionId));
      return;
    }
    const ok = await onMove(at);
    setBusy(false);
    if (ok) onClose();
  };

  return (
    <form data-testid="quick-reschedule" onSubmit={submit} className="flex w-64 max-w-full flex-col gap-2.5">
      <p className="text-[13px] font-medium text-foreground">
        {intl.formatMessage({ id: "calendar.reschedule.title", defaultMessage: "Move to" })}
      </p>
      <div className="flex gap-2">
        <label className="flex min-w-0 flex-1 flex-col gap-1 text-[11px] text-dim">
          {intl.formatMessage({ id: "calendar.reschedule.date", defaultMessage: "Date" })}
          <DateField
            data-testid="quick-reschedule-date"
            value={date}
            min={format(new Date(), "yyyy-MM-dd")}
            onValueChange={(value) => {
              setDate(value);
              setTaken(false);
            }}
            autoFocus
          />
        </label>
        <label className="flex w-24 shrink-0 flex-col gap-1 text-[11px] text-dim">
          {intl.formatMessage({ id: "calendar.reschedule.time", defaultMessage: "Time" })}
          <TimeField
            step={900}
            data-testid="quick-reschedule-time"
            value={time}
            onValueChange={(value) => {
              setTime(value);
              setTaken(false);
            }}
          />
        </label>
      </div>
      {queueSlot && (
        <button
          type="button"
          data-testid="quick-reschedule-queue-slot"
          onClick={() => {
            setDate(format(queueSlot, "yyyy-MM-dd"));
            setTime(format(queueSlot, "HH:mm"));
            setRef(queueSlot);
            setPicked(queueSlot);
            setTaken(false);
          }}
          className="inline-flex h-7 items-center gap-1.5 self-start pointer-coarse:h-11 rounded-lg border border-line2 bg-background px-2 text-[12px] text-foreground hover:border-spot-text hover:text-spot-text [&_svg]:size-3.5"
        >
          <ListOrdered aria-hidden />
          {intl.formatMessage(
            { id: "calendar.reschedule.next_queue_slot", defaultMessage: "Next queue slot · {when}" },
            { when: moveLabel(queueSlot, intl) },
          )}
        </button>
      )}
      {taken && (
        <p role="alert" data-testid="quick-reschedule-taken" className="text-[11.5px] text-block-text">
          {intl.formatMessage({
            id: "calendar.reschedule.slot_taken",
            defaultMessage: "That slot was just taken — pick another",
          })}
        </p>
      )}
      {past && (
        <p role="alert" className="text-[11.5px] text-block-text">
          {intl.formatMessage({ id: "calendar.reschedule.past", defaultMessage: "Pick a time that hasn't passed." })}
        </p>
      )}
      {gap && (
        <p role="alert" data-testid="quick-reschedule-gap" className="text-[11.5px] text-block-text">
          {intl.formatMessage({
            id: "calendar.reschedule.gap",
            defaultMessage: "The clocks skip that time on that day — pick another.",
          })}
        </p>
      )}
      <div className="flex justify-end gap-1.5">
        <button
          type="button"
          onClick={onClose}
          className="h-8 rounded-lg border border-line2 bg-background px-3 pointer-coarse:h-11 text-[13px] text-foreground hover:border-foreground"
        >
          {intl.formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}
        </button>
        <button
          type="submit"
          data-testid="quick-reschedule-submit"
          disabled={!at || past || same || busy}
          className={cn(
            "h-8 rounded-lg bg-spot px-3 pointer-coarse:h-11 text-[13px] font-medium text-spot-ink hover:bg-spot/90",
            "disabled:pointer-events-none disabled:opacity-50",
          )}
        >
          {intl.formatMessage({ id: "calendar.reschedule.move", defaultMessage: "Move" })}
        </button>
      </div>
    </form>
  );
}
