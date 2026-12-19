"use client";

import * as React from "react";
import { ChevronDownIcon, Search, CheckIcon } from "lucide-react";

import { cn } from "@/lib/utils";

export interface SearchableSelectOption {
  value: string;
  /** Text used when filtering — all lowercased substring-matched against the query. */
  searchText: string;
  disabled?: boolean;
}

interface SearchableSelectProps<T extends SearchableSelectOption> {
  options: T[];
  value: string | null;
  onChange: (value: string) => void;
  renderItem: (option: T) => React.ReactNode;
  renderValue?: (option: T | null) => React.ReactNode;
  placeholder?: string;
  searchPlaceholder?: string;
  emptyLabel?: string;
  disabled?: boolean;
  triggerClassName?: string;
  contentClassName?: string;
}

export function SearchableSelect<T extends SearchableSelectOption>({
  options,
  value,
  onChange,
  renderItem,
  renderValue,
  placeholder = "Select…",
  searchPlaceholder = "Search…",
  emptyLabel = "No matches",
  disabled,
  triggerClassName,
  contentClassName,
}: SearchableSelectProps<T>) {
  const [open, setOpen] = React.useState(false);
  const [query, setQuery] = React.useState("");
  const [highlight, setHighlight] = React.useState(0);
  const rootRef = React.useRef<HTMLDivElement | null>(null);
  const inputRef = React.useRef<HTMLInputElement | null>(null);
  const listRef = React.useRef<HTMLDivElement | null>(null);

  const selected = React.useMemo(
    () => options.find((o) => o.value === value) ?? null,
    [options, value],
  );

  const filtered = React.useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return options;
    return options.filter((o) => o.searchText.toLowerCase().includes(q));
  }, [options, query]);

  // Reset highlight when query/filtered changes
  React.useEffect(() => {
    setHighlight(0);
  }, [query, open]);

  // Outside click to close
  React.useEffect(() => {
    if (!open) return;
    function onDocClick(e: MouseEvent) {
      if (!rootRef.current) return;
      if (!rootRef.current.contains(e.target as Node)) setOpen(false);
    }
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, [open]);

  // Focus search input on open
  React.useEffect(() => {
    if (open) {
      // Delay to ensure the input is mounted
      requestAnimationFrame(() => inputRef.current?.focus());
    } else {
      setQuery("");
    }
  }, [open]);

  // Keep highlighted item visible
  React.useEffect(() => {
    if (!open || !listRef.current) return;
    const el = listRef.current.querySelector<HTMLElement>(
      `[data-index="${highlight}"]`,
    );
    if (el) el.scrollIntoView({ block: "nearest" });
  }, [highlight, open, filtered]);

  function pickIndex(idx: number) {
    const opt = filtered[idx];
    if (!opt || opt.disabled) return;
    onChange(opt.value);
    setOpen(false);
  }

  function onKeyDown(e: React.KeyboardEvent) {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setHighlight((h) => {
        for (let i = 1; i <= filtered.length; i++) {
          const next = (h + i) % filtered.length;
          if (!filtered[next]?.disabled) return next;
        }
        return h;
      });
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setHighlight((h) => {
        for (let i = 1; i <= filtered.length; i++) {
          const next = (h - i + filtered.length) % filtered.length;
          if (!filtered[next]?.disabled) return next;
        }
        return h;
      });
    } else if (e.key === "Enter") {
      e.preventDefault();
      pickIndex(highlight);
    } else if (e.key === "Escape") {
      e.preventDefault();
      setOpen(false);
    }
  }

  return (
    <div ref={rootRef} className="relative">
      <button
        type="button"
        disabled={disabled}
        onClick={() => setOpen((v) => !v)}
        className={cn(
          "flex w-full items-center justify-between gap-2 rounded-xl border border-input bg-card px-4 py-2 text-left text-sm text-foreground transition-all outline-none cursor-pointer",
          "focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]",
          "disabled:cursor-not-allowed disabled:opacity-50 disabled:bg-muted",
          "min-h-10",
          triggerClassName,
        )}
        aria-haspopup="listbox"
        aria-expanded={open}
      >
        <span className="flex min-w-0 flex-1 items-center">
          {selected ? (
            renderValue ? (
              renderValue(selected)
            ) : (
              renderItem(selected)
            )
          ) : (
            <span className="text-muted-foreground">{placeholder}</span>
          )}
        </span>
        <ChevronDownIcon className="size-4 shrink-0 text-muted-foreground opacity-70" />
      </button>

      {open && (
        <div
          className={cn(
            "absolute left-0 right-0 top-full z-50 mt-1 overflow-hidden rounded-xl border border-line2 bg-card shadow-float",
            contentClassName,
          )}
          role="listbox"
        >
          <div className="flex items-center gap-2 border-b border-border px-3 py-2">
            <Search className="size-4 shrink-0 text-muted-foreground" />
            <input
              ref={inputRef}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={onKeyDown}
              placeholder={searchPlaceholder}
              className="w-full border-0 bg-transparent p-0 text-sm outline-none placeholder:text-muted-foreground"
            />
          </div>
          <div
            ref={listRef}
            className="max-h-72 overflow-y-auto p-1"
            onKeyDown={onKeyDown}
          >
            {filtered.length === 0 ? (
              <div className="px-3 py-6 text-center text-sm text-muted-foreground">
                {emptyLabel}
              </div>
            ) : (
              filtered.map((opt, idx) => {
                const isSelected = opt.value === value;
                const isHighlight = idx === highlight;
                return (
                  <div
                    key={opt.value}
                    data-index={idx}
                    role="option"
                    aria-selected={isSelected}
                    aria-disabled={opt.disabled || undefined}
                    onMouseEnter={() => setHighlight(idx)}
                    onClick={() => pickIndex(idx)}
                    className={cn(
                      "flex cursor-pointer items-center gap-2 px-2 py-1.5 text-sm transition-colors",
                      isHighlight && !opt.disabled
                        ? "bg-spot/[0.07] text-foreground"
                        : "text-foreground",
                      opt.disabled && "cursor-not-allowed opacity-50",
                    )}
                  >
                    <div className="min-w-0 flex-1">{renderItem(opt)}</div>
                    {isSelected && (
                      <CheckIcon className="size-4 shrink-0 text-spot-text" />
                    )}
                  </div>
                );
              })
            )}
          </div>
        </div>
      )}
    </div>
  );
}
