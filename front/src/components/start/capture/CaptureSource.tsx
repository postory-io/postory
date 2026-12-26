"use client";

import { Globe, Quote, TriangleAlert, X } from "lucide-react";
import { useIntl } from "react-intl";

import { GLASS_POPOVER } from "@/components/chat/composer/glass";
import { cn } from "@/lib/utils";

import type { StartCapture } from "./captureFragment";

/**
 * The shared source above the composer's instruction: the page
 * (title and URL) or the selected text, quoted, with the way to remove it (none
 * in a chat whose refused first message carries it: the server holds it).
 * Read-only: what is sent is the instruction below plus this, as data.
 * `ph-mask ph-no-capture`: the source stays out of session replay and
 * autocapture until it is sent (as the visitor's text in tweet-preview).
 */
export function CaptureSource({
  capture,
  onRemove,
  compact = false,
}: {
  capture: StartCapture;
  onRemove?: () => void;
  compact?: boolean;
}) {
  const intl = useIntl();
  const Icon = capture.kind === "page" ? Globe : Quote;
  return (
    <figure data-testid="start-capture-source" className="ph-mask ph-no-capture m-0 flex w-full min-w-0 items-start gap-2 py-0.5">
      <Icon aria-hidden className="mt-0.5 size-4 shrink-0 text-dim" />
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        {capture.kind === "selection" && (
          <blockquote
            data-testid="start-capture-quote"
            className={cn(
              "m-0 overflow-y-auto whitespace-pre-wrap border-l-2 border-glass-line pl-2 text-[13px] text-ink [overflow-wrap:anywhere]",
              compact ? "max-h-12" : "max-h-32",
            )}
          >
            {capture.text}
          </blockquote>
        )}
        <figcaption className="flex min-w-0 flex-col text-[12px] leading-snug text-dim">
          {capture.title && (
            <span className={cn("truncate", capture.kind === "page" && "text-[13px] font-medium text-ink")}>{capture.title}</span>
          )}
          <span className="truncate">
            {capture.kind === "page" ? capture.url : intl.formatMessage(
              { id: "start.capture.from_host", defaultMessage: "from {host}" },
              { host: capture.host },
            )}
          </span>
        </figcaption>
      </div>
      {onRemove && <button
        type="button"
        onClick={onRemove}
        data-testid="start-capture-remove"
        aria-label={intl.formatMessage({ id: "start.capture.remove", defaultMessage: "Remove source" })}
        className="tap-target inline-flex size-6 shrink-0 items-center justify-center rounded-md text-dim transition-colors hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <X aria-hidden className="size-3.5" />
      </button>}
    </figure>
  );
}

/** Why an arrived capture seeded nothing, above the composer. */
export function CaptureNotice({ text, onDismiss }: { text: string; onDismiss: () => void }) {
  const intl = useIntl();
  return (
    <div
      role="status"
      data-testid="start-capture-notice"
      className={cn(GLASS_POPOVER, "mb-2 flex items-center gap-3 rounded-2xl px-3 py-2")}
    >
      <TriangleAlert aria-hidden className="size-4 shrink-0 text-dim" />
      <span className="min-w-0 flex-1 text-[13px] text-foreground">{text}</span>
      <button
        type="button"
        onClick={onDismiss}
        aria-label={intl.formatMessage({ id: "start.capture.dismiss_notice", defaultMessage: "Dismiss" })}
        className="tap-target inline-flex size-6 shrink-0 items-center justify-center rounded-md text-dim transition-colors hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <X aria-hidden className="size-3.5" />
      </button>
    </div>
  );
}
