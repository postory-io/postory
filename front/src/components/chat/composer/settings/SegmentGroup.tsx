"use client";

import * as React from "react";
import { Check, X } from "lucide-react";

import { cn } from "@/lib/utils";

import { SettingsSectionLabelContext } from "./SettingsSection";
import { Hint } from "@/components/ui/tooltip";
import { lineKey } from "@/lib/direction";

export interface SegmentOption {
  value: string;
  label: string;
  /** Its accessible name where the label alone does not say it ("280" → "280 (X)"). */
  name?: string;
  /** Drawn above the label (a tile) or before it (a segment; a list row, beside the label and its hint). */
  icon?: React.ReactNode;
  /** A small mark on the option's corner ("VIP", "New", a price). */
  badge?: string;
  /** A second, smaller line under the label (a maker, a price). */
  hint?: string;
  /** `list`: a mark at the label's end (a skill's kind pill), `label` its words for the option's name. */
  tag?: { label: string; node: React.ReactNode };
  /** `list`: a control at the hint line's end (a skill's Edit link), drawn on hover and focus, always on touch; never inside the row's button. */
  action?: React.ReactNode;
  /** `row`: a short fact at the row's end, before the check (a price). */
  meta?: string;
  /** A short meta ("Free") takes only its own width, leaving a narrow row's name its room. */
  metaFit?: boolean;
  /**
   * `row`: controls under the hint (a model's ability icons), beside the row's button, never inside it. `tabbable`:
   * whether they take a Tab stop now (the row that has the group's own, and a dead one, which has none).
   */
  footer?: (tabbable: boolean) => React.ReactNode;
  disabled?: boolean;
}

type SegmentVariant = "segment" | "tile" | "list" | "card" | "row";

/** How the options sit on the track. `auto`: one row up to four, else a wrapping grid. */
export type SegmentColumns = "auto" | 1 | 2 | 3 | 4 | 5 | 6 | 7;

interface CommonProps {
  options: SegmentOption[];
  /** Its accessible name; inside a SettingsSection the section's label names it. */
  "aria-label"?: string;
  disabled?: boolean;
  columns?: SegmentColumns;
  /** With `columns` auto and many options: the narrowest an option gets before the grid wraps (a CSS length; default 6.5rem). */
  minItemWidth?: string;
  /**
   * `tile`: icon above the label (RatioTiles). `list`: left-aligned rows, a larger label and hint.
   * `card`: a small picture, the label and its one line (the post formats). `row`: a model list — a mark,
   * the label with its badge, one line on when to use it, a fact at the end and a check on the chosen one.
   */
  variant?: SegmentVariant;
  className?: string;
  "data-testid"?: string;
}

export interface SegmentGroupProps extends CommonProps {
  /** The selected value; null selects none. */
  value: string | null;
  onChange: (value: string) => void;
  /** A click (or Enter) on an option, the chosen one too: a panel of one choice closes on it. Arrows only move. */
  onPick?: (value: string) => void;
  /** A click on the chosen option clears the choice (a `row`'s check turns to × on hover); none: a choice stays. */
  onClear?: () => void;
}

export interface MultiSegmentGroupProps extends CommonProps {
  values: string[];
  onToggle: (value: string) => void;
  /** A first segment that clears the selection ("Auto"), on while none is selected. */
  clearOption?: { label: string; onClear: () => void };
}

const COLUMNS: Record<Exclude<SegmentColumns, "auto">, string> = {
  1: "grid-cols-1",
  2: "grid-cols-2",
  3: "grid-cols-3",
  4: "grid-cols-4",
  5: "grid-cols-5",
  6: "grid-cols-6",
  7: "grid-cols-7",
};

function trackLayout(columns: SegmentColumns, count: number, variant: SegmentVariant, minItemWidth?: string) {
  if (columns !== "auto") return { className: COLUMNS[columns] };
  if (variant === "tile") return { style: { gridTemplateColumns: `repeat(auto-fit, minmax(${minItemWidth ?? "3.25rem"}, 1fr))` } };
  if (count <= 4) return { className: "grid-flow-col auto-cols-fr" };
  return { style: { gridTemplateColumns: `repeat(auto-fill, minmax(${minItemWidth ?? "6.5rem"}, 1fr))` } };
}

/** The room a row's action takes, only while it shows. */
const ACTION_GAP = "group-hover/opt:pr-7 group-focus-within/opt:pr-7 [@media(hover:none)]:pr-7";

interface TrackItem {
  key: string;
  option: SegmentOption;
  on: boolean;
  role: "radio" | "checkbox" | "button";
  onSelect: () => void;
  onPick?: () => void;
  /** A click on it, chosen, clears it. */
  clearable?: boolean;
}

/**
 * The shared track: a subtle filled bar, its options spread evenly, the selected
 * one a raised segment. Roving focus: one Tab stop, arrows and Home/End move;
 * a single select follows the focus (the radio pattern).
 */
function SegmentTrack({
  items,
  role,
  selectOnMove,
  disabled,
  columns = "auto",
  minItemWidth,
  variant = "segment",
  className,
  "aria-label": ariaLabel,
  "data-testid": testId,
  clearTitle,
}: Omit<CommonProps, "options"> & { items: TrackItem[]; role: "radiogroup" | "group"; selectOnMove: boolean; clearTitle?: string }) {
  const labelledBy = React.useContext(SettingsSectionLabelContext);
  const baseId = React.useId();
  const refs = React.useRef<Array<HTMLButtonElement | null>>([]);
  const enabled = (index: number) => !disabled && !items[index]?.option.disabled;
  const firstOn = items.findIndex((item, index) => item.on && enabled(index));
  const [focusIndex, setFocusIndex] = React.useState<number | null>(null);
  const tabStop = focusIndex ?? (firstOn >= 0 ? firstOn : items.findIndex((_, index) => enabled(index)));

  const move = (from: number, step: number) => {
    const count = items.length;
    for (let i = 1; i <= count; i += 1) {
      const next = (from + step * i + count * i) % count;
      if (enabled(next)) return next;
    }
    return from;
  };
  const onKeyDown = (event: React.KeyboardEvent, index: number) => {
    let next: number | null = null;
    if (lineKey(event.key) === "ArrowRight" || event.key === "ArrowDown") next = move(index, 1);
    else if (lineKey(event.key) === "ArrowLeft" || event.key === "ArrowUp") next = move(index, -1);
    else if (event.key === "Home") next = move(-1 + items.length, 1);
    else if (event.key === "End") next = move(0, -1);
    if (next === null) return;
    event.preventDefault();
    setFocusIndex(next);
    refs.current[next]?.focus();
    if (selectOnMove && next !== index) items[next].onSelect();
  };

  const layout = trackLayout(columns, items.length, variant, minItemWidth);
  return (
    <div
      role={role}
      aria-label={ariaLabel}
      aria-labelledby={ariaLabel ? undefined : labelledBy}
      aria-disabled={disabled || undefined}
      data-testid={testId}
      className={cn(
        "grid",
        variant === "row" ? "gap-0.5" : variant === "card" ? "gap-1.5" : "gap-1 rounded-md bg-seg-track p-0.5",
        layout.className,
        className,
      )}
      style={layout.style}
    >
      {items.map((item, index) => {
        const { option, on } = item;
        const off = !enabled(index);
        const list = variant === "list";
        const action = list ? option.action : undefined;
        if (variant === "row" || variant === "card") {
          const row = variant === "row";
          const describedBy = [option.badge && `${baseId}-b${index}`, option.hint && `${baseId}-h${index}`, option.meta && `${baseId}-m${index}`]
            .filter(Boolean).join(" ");
          const footer = row ? option.footer : undefined;
          const button = (
            <button
              ref={(node) => { refs.current[index] = node; }}
              type="button"
              role={item.role}
              aria-checked={item.role === "button" ? undefined : on}
              aria-pressed={item.role === "button" ? on : undefined}
              aria-label={option.name ?? option.label}
              aria-describedby={[describedBy, footer && `${baseId}-f${index}`].filter(Boolean).join(" ") || undefined}
              disabled={off}
              tabIndex={index === tabStop ? 0 : -1}
              onFocus={() => setFocusIndex(index)}
              onBlur={() => setFocusIndex(null)}
              onKeyDown={(event) => onKeyDown(event, index)}
              onClick={() => { item.onSelect(); item.onPick?.(); }}
              data-state={on ? "on" : "off"}
              className={cn(
                "group/row relative flex min-w-0 cursor-pointer rounded-lg text-left transition-colors",
                "outline-none",
                "disabled:cursor-not-allowed disabled:opacity-40",
                row ? "min-h-14 items-center gap-3 px-2 py-2" : "flex-col gap-2.5 p-3",
                // On a phone the name, the price and the line stack, each the width of the row.
                row && "max-sm:grid max-sm:grid-cols-[auto_minmax(0,1fr)_auto] max-sm:gap-y-0.5",
                // A row's fill, hover and focus ring are on the box round it and its footer.
                row
                  ? cn("w-full", footer && "pb-1", on ? "text-ink" : "text-dim")
                  : cn("focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring", on
                    ? "bg-seg-on text-ink shadow-seg-on"
                    : "bg-seg-track text-dim enabled:hover:bg-glass-chip-hover"),
              )}
            >
              {option.icon && (
                <span
                  aria-hidden
                  className={cn(
                    "flex shrink-0 items-center",
                    row ? "size-9 justify-center rounded-lg bg-glass-chip text-ink max-sm:row-span-3 [&_svg]:size-[18px]" : on ? "text-spot-text" : "text-faint",
                  )}
                >
                  {option.icon}
                </span>
              )}
              <span className={cn("flex min-w-0 flex-1 flex-col gap-0.5", row && "max-sm:contents")}>
                <span className={cn("flex min-w-0 items-center gap-2", row && "max-sm:col-start-2 max-sm:row-start-1")}>
                  <span className={cn("min-w-0 truncate text-sm font-medium leading-5 text-ink", row && "max-sm:whitespace-normal")}>{option.label}</span>
                  {option.badge && (
                    <span id={`${baseId}-b${index}`} className="shrink-0 rounded-full bg-spot/30 px-2 text-[11px] font-medium leading-[18px] text-spot-text dark:bg-spot/15">
                      {option.badge}
                    </span>
                  )}
                </span>
                {option.hint && <span id={`${baseId}-h${index}`} className={cn("text-[12.5px] leading-[17px] text-dim", row && "max-sm:col-start-2 max-sm:row-start-3")}>{option.hint}</span>}
              </span>
              {option.meta && <span id={`${baseId}-m${index}`} className={cn(
                "shrink-0 text-right text-xs tabular-nums text-dim", !option.metaFit && "sm:min-w-[8rem]",
                row && "max-sm:col-start-2 max-sm:row-start-2 max-sm:text-left",
              )}>{option.meta}</span>}
              {row && (on && item.clearable ? (
                // The chosen row, clearable: its check turns to × under the pointer, a click clears it.
                <span aria-hidden className="relative size-4 shrink-0 max-sm:col-start-3 max-sm:row-span-3 max-sm:row-start-1">
                  <Check className="absolute inset-0 size-4 text-spot-text transition-opacity group-hover/row:opacity-0" />
                  <X className="absolute inset-0 size-4 text-ink opacity-0 transition-opacity group-hover/row:opacity-100" />
                </span>
              ) : (
                <Check aria-hidden className={cn("size-4 shrink-0 text-spot-text transition-opacity max-sm:col-start-3 max-sm:row-span-3 max-sm:row-start-1", on ? "opacity-100" : "opacity-0")} />
              ))}
            </button>
          );
          // The chosen clearable row says what a click does in the app's hint (no native title); the
          // tree is the same with or without it, or a footer, so choosing a row never remounts it nor drops its focus.
          const choice = (
            <Hint key={row ? undefined : item.key} content={on && item.clearable ? clearTitle : undefined} wrapperClassName="min-w-0">
              {button}
            </Hint>
          );
          if (!row) return choice;
          return (
            <div key={item.key} className={cn(
              "grid min-w-0 rounded-lg transition-colors has-[[data-state]:focus-visible]:ring-2 has-[[data-state]:focus-visible]:ring-inset has-[[data-state]:focus-visible]:ring-ring",
              on ? "bg-seg-on shadow-seg-on" : !off && "hover:bg-glass-hover",
            )}>
              {choice}
              {/* From the text column's left (the row's padding, mark and gap), the icons' own inset taken off. */}
              {footer && <span id={`${baseId}-f${index}`} className={cn("flex pr-2 pb-1.5", option.icon ? "pl-[51px]" : "pl-1", off && "opacity-40")}>
                {footer(off || index === tabStop)}
              </span>}
            </div>
          );
        }
        const button = (
          <button
            key={action ? undefined : item.key}
            ref={(node) => { refs.current[index] = node; }}
            type="button"
            role={item.role}
            aria-checked={item.role === "button" ? undefined : on}
            aria-pressed={item.role === "button" ? on : undefined}
            aria-label={option.name || option.hint || option.badge || option.tag
              ? `${option.name ?? option.label}${option.tag ? `, ${option.tag.label}` : ""}${option.hint ? `, ${option.hint}` : ""}${option.badge ? ` (${option.badge})` : ""}`
              : undefined}
            disabled={off}
            tabIndex={index === tabStop ? 0 : -1}
            onFocus={() => setFocusIndex(index)}
            onBlur={() => setFocusIndex(null)}
            onKeyDown={(event) => onKeyDown(event, index)}
            onClick={() => { item.onSelect(); item.onPick?.(); }}
            data-state={on ? "on" : "off"}
            className={cn(
              "relative flex min-w-0 rounded-md leading-tight transition-colors",
              list ? "items-start justify-center text-left text-sm" : "items-center justify-center text-center text-[13px]",
              "outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
              "disabled:cursor-not-allowed disabled:opacity-40",
              variant === "tile"
                ? "min-h-14 flex-col gap-1 px-1 py-2"
                : list
                  ? cn("min-h-9 flex-col gap-0.5 py-1.5 pr-3", option.icon ? "min-h-12 pl-12.5" : "pl-3 pointer-coarse:min-h-11")
                  : cn("min-h-8 gap-1.5 px-1 py-1 pointer-coarse:min-h-10", option.hint && "flex-col gap-0.5"),
              // The track: the chosen segment a brighter fill, the rest transparent and muted.
              on ? "bg-seg-on text-ink shadow-seg-on" : "text-dim enabled:hover:bg-glass-hover enabled:hover:text-ink",
            )}
          >
            {option.icon && (
              <span aria-hidden className={cn("flex shrink-0 items-center justify-center", list && "absolute left-2 top-1/2 -translate-y-1/2")}>{option.icon}</span>
            )}
            {list && option.tag ? (
              <span className={cn("flex w-full min-w-0 items-center gap-2", action && !option.hint && ACTION_GAP)}>
                <span className="min-w-0 flex-1 break-words">{option.label}</span>
                <span aria-hidden className="flex shrink-0">{option.tag.node}</span>
              </span>
            ) : (
              <span className={cn("min-w-0 max-w-full break-words", action && !option.hint && ACTION_GAP)}>{option.label}</span>
            )}
            {option.hint && (
              // max-w-full: in the column (flex-col, centred) a span is as wide as its text, so truncate needs a cap.
              <Hint content={option.hint} clipped tapToOpen={false}>
                <span className={cn("min-w-0 max-w-full truncate", list ? "text-[12.5px]" : "text-[11px]", action && ACTION_GAP, on ? "text-dim" : "text-faint")}>{option.hint}</span>
              </Hint>
            )}
            {option.badge && (
              <span aria-hidden className="absolute right-0.5 top-0.5 rounded-full bg-spot px-1.5 text-[9.5px] font-medium leading-[14px] text-spot-ink">
                {option.badge}
              </span>
            )}
          </button>
        );
        if (!action) return button;
        return (
          <div key={item.key} className="group/opt relative grid min-w-0">
            {button}
            <span className="absolute bottom-0.5 right-1.5 flex opacity-0 transition-opacity group-hover/opt:opacity-100 group-focus-within/opt:opacity-100 [@media(hover:none)]:opacity-100">
              {action}
            </span>
          </div>
        );
      })}
    </div>
  );
}

/** A full-width segmented single select (radiogroup): one value or none. */
export function SegmentGroup({ options, value, onChange, onPick, onClear, clearTitle, ...rest }: SegmentGroupProps & { clearTitle?: string }) {
  const items = options.map<TrackItem>((option) => ({
    key: option.value,
    option,
    on: option.value === value,
    role: "radio",
    onSelect: () => (onClear && option.value === value ? onClear() : onChange(option.value)),
    ...(onPick ? { onPick: () => onPick(option.value) } : {}),
    ...(onClear ? { clearable: true } : {}),
  }));
  return <SegmentTrack {...rest} items={items} role="radiogroup" selectOnMove clearTitle={clearTitle} />;
}

/** The same track as toggles (checkboxes): several values, an optional clearing first segment. */
export function MultiSegmentGroup({ options, values, onToggle, clearOption, ...rest }: MultiSegmentGroupProps) {
  const items = options.map<TrackItem>((option) => ({
    key: option.value,
    option,
    on: values.includes(option.value),
    role: "checkbox",
    onSelect: () => onToggle(option.value),
  }));
  if (clearOption) {
    items.unshift({
      key: "\u0000clear",
      option: { value: "", label: clearOption.label },
      on: values.length === 0,
      role: "button",
      onSelect: clearOption.onClear,
    });
  }
  return <SegmentTrack {...rest} items={items} role="group" selectOnMove={false} />;
}
