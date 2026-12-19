"use client";

import * as React from "react";

import { cn } from "@/lib/utils";

/** The id of the section's label, which a SegmentGroup inside takes as its name. */
export const SettingsSectionLabelContext = React.createContext<string | undefined>(undefined);

export interface SettingsSectionProps {
  label: string;
  /** A short note after the label ("set for this chat"). */
  aside?: React.ReactNode;
  children: React.ReactNode;
  /** A small control right after the label (a search toggle); it never makes the label's line taller. */
  action?: React.ReactNode;
  /** The label is heard, not seen (a tab above already says it). */
  hideLabel?: boolean;
  /** In a SettingsPanel of columns: one column (else two). */
  half?: boolean;
  className?: string;
  "data-testid"?: string;
}

/** One labelled section of a SettingsPanel: its label above its track. */
export function SettingsSection({ label, aside, action, hideLabel, half, children, className, "data-testid": testId }: SettingsSectionProps) {
  const labelId = React.useId();
  return (
    <section className={cn("flex min-w-0 flex-col gap-1.5", half ? "col-span-1" : "col-span-2", className)} data-testid={testId}>
      <div className={hideLabel ? "sr-only" : "flex items-baseline gap-2"}>
        <h3 id={labelId} className="text-[13px] leading-[18px] font-normal text-faint">{label}</h3>
        {aside && <span className="text-xs text-faint">{aside}</span>}
        {action && <span className="-my-1.5 -ml-1 flex self-center">{action}</span>}
      </div>
      <SettingsSectionLabelContext.Provider value={labelId}>{children}</SettingsSectionLabelContext.Provider>
    </section>
  );
}
