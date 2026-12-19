"use client"

import type { ReactNode } from "react"
import { Info } from "lucide-react"
import { useIntl } from "react-intl"

/** The shared text changed under an account's own version: take it, or keep the own one. */
export function StaleVersionLine({ text, onUpdate, onKeep, testId }: {
  text: ReactNode
  onUpdate: () => void
  onKeep: () => void
  testId: string
}) {
  const { formatMessage } = useIntl()
  return (
    <div role="status" data-testid={testId} className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg bg-muted/60 px-2.5 py-1.5 text-xs text-muted-foreground">
      <span className="inline-flex items-start gap-1">
        <Info className="mt-px size-3.5 shrink-0" aria-hidden="true" />
        <span>{text}</span>
      </span>
      <button type="button" onClick={onUpdate} data-testid={`${testId}-update`} className="cursor-pointer font-medium text-spot-text underline-offset-2 hover:underline">
        {formatMessage({ id: "composer.versions.update", defaultMessage: "Update to the shared text" })}
      </button>
      <button type="button" onClick={onKeep} data-testid={`${testId}-keep`} className="cursor-pointer underline-offset-2 hover:text-foreground hover:underline">
        {formatMessage({ id: "composer.versions.keep", defaultMessage: "Keep mine" })}
      </button>
    </div>
  )
}
