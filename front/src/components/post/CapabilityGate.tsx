"use client"

import type { ReactElement } from "react"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"

/**
 * A control a network does not take, disabled with its reason: the reason on
 * hover (a disabled button fires no events, so the tooltip hangs on the span
 * around it) and to a screen reader (`reasonId`, which the control names in
 * its `aria-describedby`). The words are the capability's (`useCapability`).
 * Not blocked, or no reason to give: the control as it is.
 */
export function CapabilityGate({
  blocked, reason, reasonId, children,
}: {
  blocked: boolean
  reason: string | null
  reasonId: string
  children: ReactElement
}) {
  if (!blocked || !reason) return children
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span className="inline-flex" data-testid={`${reasonId}-gate`}>
          {children}
          <span id={reasonId} className="sr-only">{reason}</span>
        </span>
      </TooltipTrigger>
      <TooltipContent>{reason}</TooltipContent>
    </Tooltip>
  )
}
