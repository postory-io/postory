"use client";

import { useId, useState } from "react";
import { useIntl } from "react-intl";
import { Check, Loader2, Plus, X } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { TimeField } from "@/components/ui/date-time-field";
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { useAccountSlots } from "@/components/connectors/useAccountSlots";
import type { PostingSlot } from "@/services/accountSlots";

const WEEKDAYS = [0, 1, 2, 3, 4, 5, 6];
const EVERY_DAY = "all";
// 2024-01-01 was a Monday: weekday n is n days after it.
const MONDAY = Date.UTC(2024, 0, 1);

interface AccountSlotsEditorProps {
  connectionId: string;
  readOnly?: boolean;
}

/** An account's weekly posting slots: where "next slot" scheduling puts posts. */
export function AccountSlotsEditor({ connectionId, readOnly = false }: AccountSlotsEditorProps) {
  const intl = useIntl();
  const { saved, draft, dirty, busy, loadFailed, add, remove, save, reset, setEnabled } =
    useAccountSlots(connectionId);
  // Slots off: no queue for this channel, the editor hidden, the saved times kept.
  const off = saved?.enabled === false;
  const [day, setDay] = useState<string>(EVERY_DAY);
  const [time, setTime] = useState("09:00");
  // The day whose own "+" is open, and the time typed there.
  const [addingDay, setAddingDay] = useState<number | null>(null);
  const [dayTime, setDayTime] = useState("09:00");
  const switchId = useId();

  const dayName = (weekday: number, width: "short" | "long" = "short") =>
    intl.formatDate(MONDAY + weekday * 86_400_000, { weekday: width, timeZone: "UTC" });

  const run = async (action: () => Promise<void>) => {
    try {
      await action();
      toast.success(
        intl.formatMessage({ id: "connectors.slots.saved", defaultMessage: "Posting slots saved" }),
      );
    } catch (err) {
      console.error("Failed to save posting slots:", err);
      toast.error(
        intl.formatMessage({
          id: "connectors.slots.save_failed",
          defaultMessage: "Couldn't save the posting slots. Try again.",
        }),
      );
    }
  };

  const toggle = async (enabled: boolean) => {
    try {
      await setEnabled(enabled);
    } catch (err) {
      console.error("Failed to switch posting slots:", err);
      toast.error(
        intl.formatMessage({
          id: "connectors.slots.save_failed",
          defaultMessage: "Couldn't save the posting slots. Try again.",
        }),
      );
    }
  };

  const sourceLabel = !saved || off
    ? null
    : saved.source === "user"
      ? intl.formatMessage({ id: "connectors.slots.source_user", defaultMessage: "Your slots" })
      : saved.source === "best_hours"
        ? intl.formatMessage({ id: "connectors.slots.source_best_hours", defaultMessage: "From your best hours" })
        : intl.formatMessage({ id: "connectors.slots.source_default", defaultMessage: "Default times" });

  // How the times are kept, said once while slots are on: unsaved ones are picked automatically
  // and recomputed on read; saved ones are the user's and never changed.
  const sourceNote = !saved || off
    ? null
    : saved.source === "user"
      ? intl.formatMessage({
          id: "connectors.slots.note_user",
          defaultMessage: "Your own times — never changed automatically. Reset to best hours to go back to automatic.",
        })
      : saved.source === "best_hours"
        ? intl.formatMessage({
            id: "connectors.slots.note_best_hours",
            defaultMessage: "Picked automatically from your best hours and updated as your stats change. Edit and save to set your own.",
          })
        : intl.formatMessage({
            id: "connectors.slots.note_default",
            defaultMessage: "Picked automatically: 2 a day until your stats show your best hours. Edit and save to set your own.",
          });

  const byDay = (weekday: number): PostingSlot[] => draft.filter((s) => s.weekday === weekday);
  const canAdd = !readOnly && !busy && /^\d{2}:\d{2}$/.test(time);
  const openDay = (weekday: number) => {
    const last = byDay(weekday).map((s) => s.time).sort().at(-1);
    // An hour after the day's last slot, else 09:00.
    const next = last ? `${String(Math.min(Number(last.slice(0, 2)) + 1, 23)).padStart(2, "0")}:${last.slice(3)}` : "09:00";
    setDayTime(next);
    setAddingDay(weekday);
  };
  const addToDay = () => {
    if (addingDay === null || !/^\d{2}:\d{2}$/.test(dayTime)) return;
    add([addingDay], dayTime);
    setAddingDay(null);
  };

  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5">
            <CardTitle>
              {intl.formatMessage({ id: "connectors.slots.title", defaultMessage: "Posting slots" })}
            </CardTitle>
            {/* A status, never a control: where the times come from. */}
            {sourceLabel && <span className="text-xs text-muted-foreground">{sourceLabel}</span>}
          </div>
          {saved && (
            <div className="ml-auto flex items-center gap-2">
              <label htmlFor={switchId} className="cursor-pointer text-sm text-dim">
                {intl.formatMessage({ id: "connectors.slots.switch_label", defaultMessage: "Use slots" })}
              </label>
              <Switch
                id={switchId}
                className="relative before:absolute before:-inset-x-1 before:top-1/2 before:h-11 before:-translate-y-1/2 before:content-['']"
                checked={!off}
                disabled={readOnly || busy}
                onCheckedChange={(enabled) => void toggle(enabled)}
                aria-label={intl.formatMessage({ id: "connectors.slots.enabled", defaultMessage: "Use posting slots" })}
              />
            </div>
          )}
        </div>
        {off ? (
          <CardDescription className="mt-2">
            {intl.formatMessage({
              id: "connectors.slots.off",
              defaultMessage: "Slots are off. Posts to this channel go out at the time you pick.",
            })}
          </CardDescription>
        ) : (
        <CardDescription className="mt-2">
          {intl.formatMessage(
            {
              id: "connectors.slots.description",
              defaultMessage:
                "Weekly times for this channel. A post added to the queue takes the first free one, keeping your posting pace. Times are in your calendar timezone ({tz}).",
            },
            { tz: saved?.tz ?? "UTC" },
          )}
          {sourceNote && <span className="mt-1 block">{sourceNote}</span>}
        </CardDescription>
        )}
      </CardHeader>
      {!off && (
      <CardContent className="space-y-4">
        {loadFailed ? (
          <p className="text-sm text-muted-foreground">
            {intl.formatMessage({
              id: "connectors.slots.load_failed",
              defaultMessage: "Couldn't load the posting slots. Reload the page to try again.",
            })}
          </p>
        ) : !saved ? (
          <div className="flex justify-center py-4">
            <Loader2 className="size-5 animate-spin text-muted-foreground" />
          </div>
        ) : (
          <>
            <ul className="divide-y divide-line2 border-y border-line2">
              {WEEKDAYS.map((weekday) => (
                <li key={weekday} className="flex items-start gap-3 py-2">
                  <span className="w-10 shrink-0 pt-1 text-xs text-dim pointer-coarse:pt-3">
                    {dayName(weekday)}
                  </span>
                  <div className="flex min-w-0 flex-1 flex-wrap gap-1.5">
                    {byDay(weekday).length === 0 && (
                      <span className="pt-1 text-xs text-muted-foreground pointer-coarse:pt-3">
                        {intl.formatMessage({ id: "connectors.slots.no_slots_day", defaultMessage: "No slots" })}
                      </span>
                    )}
                    {byDay(weekday).map((slot) => (
                      <span
                        key={slot.time}
                        className="inline-flex h-7 items-center gap-1 rounded-md border border-line2 bg-panel pl-2 pr-1 font-mono text-xs pointer-coarse:h-10 pointer-coarse:text-sm"
                      >
                        {slot.time}
                        {!readOnly && (
                          <button
                            type="button"
                            onClick={() => remove(slot)}
                            disabled={busy}
                            className="inline-flex size-5 pointer-coarse:size-9 items-center justify-center rounded text-dim hover:bg-mass hover:text-foreground"
                            aria-label={intl.formatMessage(
                              { id: "connectors.slots.remove", defaultMessage: "Remove {day} {time}" },
                              { day: dayName(slot.weekday, "long"), time: slot.time },
                            )}
                          >
                            <X className="size-3" />
                          </button>
                        )}
                      </span>
                    ))}
                    {!readOnly && (addingDay === weekday ? (
                      <span className="inline-flex h-7 items-center gap-1 pointer-coarse:h-10">
                        <TimeField
                          autoFocus
                          value={dayTime}
                          onValueChange={setDayTime}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") { e.preventDefault(); addToDay(); }
                            if (e.key === "Escape") setAddingDay(null);
                          }}
                          disabled={busy}
                          aria-label={intl.formatMessage(
                            { id: "connectors.slots.day_time", defaultMessage: "New slot time for {day}" },
                            { day: dayName(weekday, "long") },
                          )}
                          className="h-7 w-auto px-2 font-mono text-xs max-md:text-base pointer-coarse:h-10"
                        />
                        <button
                          type="button"
                          onClick={addToDay}
                          disabled={busy || !/^\d{2}:\d{2}$/.test(dayTime)}
                          className="inline-flex size-7 pointer-coarse:size-10 items-center justify-center rounded-md border border-line2 text-dim hover:bg-mass hover:text-foreground disabled:opacity-50"
                          aria-label={intl.formatMessage(
                            { id: "connectors.slots.add_to_day", defaultMessage: "Add slot on {day}" },
                            { day: dayName(weekday, "long") },
                          )}
                        >
                          <Check className="size-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => setAddingDay(null)}
                          className="inline-flex size-7 pointer-coarse:size-10 items-center justify-center rounded-md text-dim hover:bg-mass hover:text-foreground"
                          aria-label={intl.formatMessage({ id: "connectors.voice.cancel", defaultMessage: "Cancel" })}
                        >
                          <X className="size-3.5" />
                        </button>
                      </span>
                    ) : (
                      <button
                        type="button"
                        onClick={() => openDay(weekday)}
                        disabled={busy}
                        className="inline-flex size-7 pointer-coarse:size-10 items-center justify-center rounded-md border border-dashed border-line2 text-dim hover:bg-mass hover:text-foreground"
                        aria-label={intl.formatMessage(
                          { id: "connectors.slots.open_day", defaultMessage: "Add a slot on {day}" },
                          { day: dayName(weekday, "long") },
                        )}
                      >
                        <Plus className="size-3.5" />
                      </button>
                    ))}
                  </div>
                </li>
              ))}
            </ul>

            {!readOnly && (
              <div className="flex flex-wrap items-center gap-2">
                <Select value={day} onValueChange={setDay} disabled={busy}>
                  <SelectTrigger
                    size="sm"
                    className="w-36"
                    aria-label={intl.formatMessage({ id: "connectors.slots.day", defaultMessage: "Day" })}
                  >
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={EVERY_DAY}>
                      {intl.formatMessage({ id: "connectors.slots.every_day", defaultMessage: "Every day" })}
                    </SelectItem>
                    {WEEKDAYS.map((weekday) => (
                      <SelectItem key={weekday} value={String(weekday)}>
                        {dayName(weekday, "long")}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <TimeField
                  value={time}
                  onValueChange={setTime}
                  disabled={busy}
                  aria-label={intl.formatMessage({ id: "connectors.slots.time", defaultMessage: "Time" })}
                  className="h-8 w-auto px-2 text-sm max-md:text-base pointer-coarse:h-10"
                />
                <Button
                  variant="outline"
                  size="sm"
                  disabled={!canAdd}
                  onClick={() => add(day === EVERY_DAY ? WEEKDAYS : [Number(day)], time)}
                >
                  <Plus className="size-4" />
                  {intl.formatMessage({ id: "connectors.slots.add", defaultMessage: "Add" })}
                </Button>
              </div>
            )}

            <p className="text-xs text-muted-foreground">
              {saved.upcoming.length > 0
                ? intl.formatMessage(
                    { id: "connectors.slots.upcoming", defaultMessage: "Next free slots: {times}" },
                    {
                      times: saved.upcoming
                        .map((at) =>
                          intl.formatDate(at, {
                            weekday: "short",
                            day: "numeric",
                            month: "short",
                            hour: "2-digit",
                            minute: "2-digit",
                            hour12: false,
                            timeZone: saved.tz,
                          }),
                        )
                        .join(" · "),
                    },
                  )
                : intl.formatMessage({
                    id: "connectors.slots.upcoming_none",
                    defaultMessage: "No free slot in the next 60 days.",
                  })}
            </p>
            {draft.length === 0 && (
              <p className="text-xs text-muted-foreground">
                {intl.formatMessage({
                  id: "connectors.slots.empty_hint",
                  defaultMessage: "With no slots, two of your best hours are used (or 09:00 and 17:00).",
                })}
              </p>
            )}
          </>
        )}
      </CardContent>
      )}
      {!readOnly && saved && !off && (
        <CardFooter className="flex flex-wrap gap-2">
          <Button size="sm" onClick={() => run(save)} disabled={!dirty || busy}>
            {busy && <Loader2 className="mr-2 size-4 animate-spin" />}
            {intl.formatMessage({ id: "connectors.slots.save", defaultMessage: "Save slots" })}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            onClick={() => run(reset)}
            disabled={busy || saved.source !== "user"}
          >
            {intl.formatMessage({ id: "connectors.slots.reset", defaultMessage: "Reset to best hours" })}
          </Button>
        </CardFooter>
      )}
    </Card>
  );
}
