"use client";

import type { ReactNode } from "react";
import { Check, Loader2 } from "lucide-react";
import { useIntl } from "react-intl";

import { cn } from "@/lib/utils";

import { MAX_INSTRUCTIONS_CHARS, type InstructionsSaveState } from "./useInstructionsAutosave";

/** The counter shows from this share of the cap on. */
const COUNTER_FROM = 0.8;

/**
 * Characters used of the instructions cap, under the textarea once the text
 * nears it; amber at the cap, red over it (a value stored before the cap).
 */
export function InstructionsCounter({ length }: { length: number }) {
  const intl = useIntl();
  if (length < MAX_INSTRUCTIONS_CHARS * COUNTER_FROM) return null;
  return (
    <p
      data-testid="instructions-counter"
      className={cn(
        "text-right text-xs tabular-nums",
        length > MAX_INSTRUCTIONS_CHARS
          ? "text-destructive"
          : length === MAX_INSTRUCTIONS_CHARS
            ? "text-wait-text"
            : "text-muted-foreground",
      )}
    >
      {intl.formatMessage(
        { id: "settings.instructions.count", defaultMessage: "{count, number} / {max, number}" },
        { count: length, max: MAX_INSTRUCTIONS_CHARS },
      )}
    </p>
  );
}

/** The quiet state of an instructions field's last save, beside its Save button. */
export function InstructionsSaveStatus({ state }: { state: InstructionsSaveState }) {
  const intl = useIntl();
  let content: ReactNode = null;
  if (state === "saving") {
    content = (
      <span className="inline-flex items-center gap-1.5 text-muted-foreground">
        <Loader2 className="size-3.5 animate-spin" />
        {intl.formatMessage({ id: "settings.instructions.saving", defaultMessage: "Saving…" })}
      </span>
    );
  } else if (state === "saved") {
    content = (
      <span className="inline-flex items-center gap-1.5 text-muted-foreground">
        <Check className="size-3.5 text-run-text" />
        {intl.formatMessage({ id: "settings.instructions.saved", defaultMessage: "Saved" })}
      </span>
    );
  } else if (state === "too_long") {
    content = (
      <span className="text-destructive">
        {intl.formatMessage(
          {
            id: "settings.instructions.too_long",
            defaultMessage: "Not saved: keep it to {max, number} characters.",
          },
          { max: MAX_INSTRUCTIONS_CHARS },
        )}
      </span>
    );
  } else if (state === "failed") {
    content = (
      <span className="text-destructive">
        {intl.formatMessage({
          id: "settings.instructions.save_failed",
          defaultMessage: "Not saved. Your text is still here; press Save to try again.",
        })}
      </span>
    );
  }
  return (
    <p role="status" aria-live="polite" data-testid="instructions-save-status" className="min-w-0 text-xs">
      {content}
    </p>
  );
}
