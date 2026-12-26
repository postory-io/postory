"use client";
import { ChevronDown, CircleAlert } from "lucide-react";
import { useIntl } from "react-intl";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { cn } from "@/lib/utils";
import { ROW_BOX_CLASS } from "./controlsRow";
import { FAILED_FILL } from "./cards/cardStatus";

/** One status of the switch: its name and, when it has one, its count (`alarm`: the count in red). */
export interface StatusOption<T extends string> {
  value: T;
  label: string;
  /** Null or absent: no count shown (still read, or none to show). */
  count?: number | null;
  /** Something failed: the count reads red, and the dropdown's trigger carries that red count while another status is open. */
  alarm?: boolean;
}

/**
 * A status's count, one chip style in both modes; red while it is an alarm. `label` marks
 * another status's alarm on the trigger: it leads with an alert icon, so a lone red "1" never
 * reads as the open status's own count ("All 1" was Failed's).
 */
function Count({ testId, count, alarm, label }: { testId: string; count: number; alarm: boolean; label?: string }) {
  return (
    <span
      data-testid={testId}
      aria-label={label}
      role={label ? "img" : undefined}
      data-alarm={alarm || undefined}
      className={cn(
        "inline-flex h-4 min-w-4 items-center justify-center gap-0.5 rounded px-1 font-mono text-[10.5px] tabular-nums",
        !alarm && "bg-muted-foreground/15 text-dim",
      )}
      // The failure red with its ink, contrast-tested in both themes (cardStatus.test).
      style={alarm ? FAILED_FILL : undefined}
    >
      {label && <CircleAlert className="size-2.5" strokeWidth={2.5} aria-hidden />}
      {count}
    </span>
  );
}

/**
 * The Calendar page's status dropdown, one in both modes:
 * words alone — no icons, no colour dots — each with its count where it
 * has one, in the row's box (`controlsRow`). The trigger names the open status
 * and its count, and while a status not open is an alarm, that status's red
 * count beside it (no dot). `testId` prefixes every part:
 * `<testId>-filter`, `-option-<v>`, `-count-<v>`, `-current-count`, `-alarm`.
 */
export function StatusSwitch<T extends string>({
  options,
  value,
  onChange,
  testId,
}: {
  options: StatusOption<T>[];
  /** The open status. */
  value: T;
  onChange: (value: T) => void;
  testId: string;
}) {
  const intl = useIntl();
  const name = intl.formatMessage({ id: "calendar.status_filter.label", defaultMessage: "Status" });
  const current = options.find((o) => o.value === value) ?? null;
  const count = (o: StatusOption<T>) =>
    o.count == null ? null : <Count testId={`${testId}-count-${o.value}`} count={o.count} alarm={!!o.alarm} />;
  const alarmElsewhere = options.find((o) => o.alarm && o.value !== value && o.count != null);
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          data-testid={`${testId}-filter`}
          data-variant="dropdown"
          aria-label={current ? `${name}: ${current.label}` : name}
          className={cn(
            ROW_BOX_CLASS,
            "tap-target gap-1.5 px-2.5 text-foreground transition-colors hover:bg-muted/50",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
          )}
        >
          {current?.label ?? name}
          {current?.count != null && (
            <Count testId={`${testId}-current-count`} count={current.count} alarm={!!current.alarm} />
          )}
          {alarmElsewhere?.count != null && (
            <Count
              testId={`${testId}-alarm`}
              count={alarmElsewhere.count}
              alarm
              label={`${alarmElsewhere.label}: ${alarmElsewhere.count}`}
            />
          )}
          <ChevronDown className="size-3 opacity-60" aria-hidden />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-44">
        {options.map((o) => (
          <DropdownMenuItem
            key={o.value}
            data-testid={`${testId}-option-${o.value}`}
            aria-current={o.value === value ? "true" : undefined}
            onClick={() => onChange(o.value)}
            className={cn("gap-2 text-xs font-medium", o.value === value && "bg-muted")}
          >
            <span className="flex-1 truncate">{o.label}</span>
            {count(o)}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
