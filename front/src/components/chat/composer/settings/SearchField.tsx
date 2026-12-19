"use client";

import * as React from "react";
import { Search } from "lucide-react";

import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

interface SearchFieldProps {
  value: string;
  onChange: (value: string) => void;
  /** Its placeholder and accessible name. */
  label: string;
  autoFocus?: boolean;
  className?: string;
  ref?: React.Ref<HTMLInputElement>;
  "data-testid"?: string;
}

/** A search field in a composer panel. Escape clears the words first; the next one closes the panel. */
export function SearchField({ value, onChange, label, autoFocus, className, ref, "data-testid": testId }: SearchFieldProps) {
  return (
    <div className={cn("relative shrink-0", className)}>
      <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-faint" aria-hidden />
      <Input
        ref={ref}
        type="search"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Escape" && value) {
            event.preventDefault();
            event.stopPropagation();
            onChange("");
          }
        }}
        placeholder={label}
        aria-label={label}
        autoFocus={autoFocus}
        data-testid={testId}
        className="h-9 border-line2 bg-transparent pl-8 max-md:h-11 [&::-webkit-search-cancel-button]:hidden"
      />
    </div>
  );
}
