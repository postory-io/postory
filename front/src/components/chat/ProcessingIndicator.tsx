"use client"

import { useContext } from "react"
import { IntlContext } from "react-intl"
import { cn } from "@/lib/utils"

/** The agent's turn is running: the dot, and its words for a screen reader. Queued (no free
 * worker yet), the words show beside it: it waits, it has not begun. */
export function ProcessingIndicator({ className, queued = false }: { className?: string; queued?: boolean }) {
  // MessageList renders outside an IntlProvider too (its English fallbacks).
  const intl = useContext(IntlContext)
  const label = queued
    ? intl?.formatMessage({ id: "chat.processing.queued", defaultMessage: "Waiting for a free slot…" }) ?? "Waiting for a free slot…"
    : intl
      ? intl.formatMessage({ id: "chat.processing.working", defaultMessage: "The agent is working…" })
      : "The agent is working…"
  return (
    <div role="status" className={cn("flex items-center", className)}>
      <span
        aria-hidden
        className="block rounded-full animate-[squish_0.7s_ease-in-out_infinite]"
        style={{
          width: 12,
          height: 12,
          backgroundColor: "var(--accent)",
        }}
      />
      <span className={queued ? "ml-2.5 text-sm text-dim" : "sr-only"} data-testid={queued ? "processing-queued" : undefined}>{label}</span>
      <style jsx>{`
        @keyframes squish {
          0%, 100% {
            transform: scaleX(0.5) scaleY(0.5);
          }
          25% {
            transform: scaleX(1) scaleY(1);
          }
          50% {
            transform: scaleX(1.3) scaleY(1.3);
          }
        }
      `}</style>
    </div>
  )
}
