"use client";

import { useEffect, useRef } from "react";
import { CalendarDays, List, type LucideIcon } from "lucide-react";
import { useIntl } from "react-intl";

import { ROW_BOX_CLASS, rowSegmentClass } from "@/components/calendar/controlsRow";
import { cn } from "@/lib/utils";

import type { CalendarPageMode } from "./types";
import { Hint } from "@/components/ui/tooltip";

/** The mode a toggle press switched to, until its row's toggle takes focus. */
let focusMode: CalendarPageMode | null = null;

interface CalendarModeToggleProps {
  mode: CalendarPageMode;
  onModeChange: (mode: CalendarPageMode) => void;
}

/**
 * The Calendar page's Calendar | List toggle: two icons in one bordered box
 * (the row's look, `controlsRow`), the last control of both modes'
 * rows under the bar (`CalendarHeader`, the list's `DraftsTopBar`). Each half is a
 * pressed-state button; the page switches mode in place (a native
 * `pushState`, as `CalendarViewLink` did), and remembers it. Both halves at
 * every width: the pressed one says where you are (was: below
 * sm only the other mode's half, a lone icon whose meaning flipped per mode).
 */
export function CalendarModeToggle({ mode, onModeChange }: CalendarModeToggleProps) {
  const intl = useIntl();
  const boxRef = useRef<HTMLDivElement>(null);
  // The other mode's row mounts its own toggle: a switch made from the toggle hands focus to it.
  useEffect(() => {
    if (focusMode !== mode) return;
    focusMode = null;
    boxRef.current?.querySelector<HTMLButtonElement>("button[aria-pressed=true]")?.focus();
  }, [mode]);
  const pick = (next: CalendarPageMode) => {
    focusMode = next;
    onModeChange(next);
  };
  return (
    <div
      ref={boxRef}
      role="group"
      aria-label={intl.formatMessage({ id: "calendar.mode.label", defaultMessage: "Calendar or list" })}
      data-testid="calendar-mode-toggle"
      className={cn(ROW_BOX_CLASS, "gap-0.5 p-0.5")}
    >
      <ModeButton
        icon={CalendarDays}
        pressed={mode === "calendar"}
        onClick={() => pick("calendar")}
        label={intl.formatMessage({ id: "calendar.mode.calendar", defaultMessage: "Calendar" })}
      />
      <ModeButton
        icon={List}
        pressed={mode === "list"}
        onClick={() => pick("list")}
        label={intl.formatMessage({ id: "calendar.mode.list", defaultMessage: "List" })}
      />
    </div>
  );
}

function ModeButton({ icon: Icon, pressed, onClick, label }: {
  icon: LucideIcon;
  pressed: boolean;
  onClick: () => void;
  label: string;
}) {
  return (
    <Hint content={label}>
      <button
        type="button"
        aria-label={label}
        aria-pressed={pressed}
        onClick={pressed ? undefined : onClick}
        className={cn(rowSegmentClass(pressed), "w-8 px-0")}
      >
        <Icon className="size-4" strokeWidth={1.75} />
      </button>
    </Hint>
  );
}
