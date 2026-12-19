"use client"

/**
 * The composer's round send / stop button, shared by both composer variants
 * (`ChatInput`'s simple and full forms). Its accessible name and its read-only
 * hint are copy, so they are localized here.
 *
 * Send and Stop share one spot, so a repeated click on Send would land on Stop
 * and cancel the run just started. When the button turns
 * from Send into Stop, Stop stays inert for STOP_ARM_DELAY_MS (shown dimmed,
 * still named "Stop", still focusable). A button that mounts already
 * loading — a reload mid-run — is armed at once. Once Stop is pressed (or
 * remembered before the run had started) it reads "Stopping…" with a spinner
 * until the turn closes.
 */
import * as React from "react"
import { ArrowUp, Loader2, Square } from "lucide-react"
import { useIntl } from "react-intl"

import { Button } from "@/components/ui/button"
import { Hint } from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"

export const STOP_ARM_DELAY_MS = 1000

export function SendStopButton({
  isLoading,
  isStopping = false,
  title,
  disabled,
  onClick,
  label,
}: {
  /** Send in words beside the arrow (the Create window's "Continue in chat"); Stop keeps its square. */
  label?: string
  isLoading: boolean
  /** Stop was pressed and the turn is still closing. */
  isStopping?: boolean
  /** Why Send is held, when the host holds it. */
  title?: string
  disabled: boolean
  onClick?: () => void
}) {
  const intl = useIntl()
  // Derived during render, so the guard holds from the very render that shows Stop.
  const [prevLoading, setPrevLoading] = React.useState(isLoading)
  const [stopGuarded, setStopGuarded] = React.useState(false)
  if (isLoading !== prevLoading) {
    setPrevLoading(isLoading)
    setStopGuarded(isLoading)
  }
  React.useEffect(() => {
    if (!stopGuarded) return
    const timer = setTimeout(() => setStopGuarded(false), STOP_ARM_DELAY_MS)
    return () => clearTimeout(timer)
  }, [stopGuarded])

  const stopping = isLoading && isStopping
  const worded = !!label && !isLoading
  const inert = isLoading && (stopGuarded || stopping)
  const stopLabel = intl.formatMessage({ id: "chat.input.stop_generating", defaultMessage: "Stop" })
  const stoppingLabel = intl.formatMessage({ id: "chat.input.stopping", defaultMessage: "Stopping…" })
  const hint = isLoading ? (stopping ? stoppingLabel : stopLabel) : title
  return (
    <span className="flex items-center gap-2">
      {stopping && (
        <span role="status" data-testid="chat-stopping" className="text-xs text-dim">
          {stoppingLabel}
        </span>
      )}
      <Hint content={hint}>
        <Button
          data-testid="chat-send"
          aria-label={
            isLoading
              ? stopping ? stoppingLabel : stopLabel
              : label ?? intl.formatMessage({ id: "chat.input.send_message", defaultMessage: "Send message" })
          }
          aria-disabled={inert || undefined}
          variant="accent"
          size={worded ? "sm" : "icon-sm"}
          // The composer row's 36px chips and their 10px corners; the colours stay the brand's.
          // Disabled it stays our lime, faded (not grey); deeper in dark, where half-faded looked ready to send.
          className={cn("h-9 rounded-[10px] dark:disabled:opacity-40", worded ? "gap-1.5 px-3.5" : "w-9", inert && "cursor-default opacity-50")}
          onClick={inert ? undefined : onClick}
          disabled={disabled}
        >
          {stopping
            ? <Loader2 className="size-4 animate-spin" />
            : isLoading ? <Square className="size-3 fill-current" />
            : worded ? <>{label}<ArrowUp className="size-4" strokeWidth={2} aria-hidden /></>
            : <ArrowUp className="size-[18px]" strokeWidth={2} />}
        </Button>
      </Hint>
    </span>
  )
}
