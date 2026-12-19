"use client";

import { useContext } from "react";
import { IntlContext, type MessageDescriptor } from "react-intl";

import { cn } from "@/lib/utils";

const STATUS_LABEL: Record<string, MessageDescriptor> = {
  pending: { id: "tools.run_status.pending", defaultMessage: "Queued" },
  running: { id: "tools.run_status.running", defaultMessage: "Running" },
  completed: { id: "tools.run_status.completed", defaultMessage: "Completed" },
  partial: { id: "tools.run_status.partial", defaultMessage: "Stopped early" },
  failed: { id: "tools.run_status.failed", defaultMessage: "Failed" },
  cancelled: { id: "tools.run_status.cancelled", defaultMessage: "Cancelled" },
};

/** A run's state beside its title. `label` overrides the shared wording where a
 *  tool names a state differently (a stopped following check is "Stopped"). */
export function RunStatusPill({
  status,
  label,
}: {
  status: string;
  label?: string;
}) {
  // Outside an IntlProvider (a bare test render) the pill reads English.
  const intl = useContext(IntlContext);
  const known = STATUS_LABEL[status];
  const text = label ?? (known ? (intl ? intl.formatMessage(known) : String(known.defaultMessage)) : status);
  // Lifecycle reads neutral; only a failure (block) and a run that stopped
  // short of its work (wait) carry a status colour.
  const tone =
    status === "failed"
      ? "border-block/40 text-block-text"
      : status === "partial"
        ? "border-wait/40 text-wait-text"
        : "border-line2 text-dim";
  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-center gap-1.5 rounded-lg border bg-panel px-1.5 py-0.5 text-[11px]",
        tone,
      )}
    >
      {text}
      {status === "running" && (
        <span className="ml-1 inline-flex items-center gap-0.5" aria-hidden>
          <span className="size-1 animate-pulse rounded-full bg-current" />
          <span
            className="size-1 animate-pulse rounded-full bg-current"
            style={{ animationDelay: "150ms" }}
          />
          <span
            className="size-1 animate-pulse rounded-full bg-current"
            style={{ animationDelay: "300ms" }}
          />
        </span>
      )}
    </span>
  );
}
