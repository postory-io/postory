"use client"

import { Frame } from "lucide-react"
import { useIntl } from "react-intl"

import { Hint } from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"

/** "Put on a background" as an icon on an image: one mark everywhere, its place and size the host's. */
export function BackdropButton({ onClick, disabledReason, className, wrapperClassName, testId }: {
  onClick: () => void
  /** Why it waits (the agent's turn runs), said in place of its name. */
  disabledReason?: string | null
  className?: string
  wrapperClassName?: string
  testId: string
}) {
  const { formatMessage } = useIntl()
  const label = formatMessage({ id: "backdrop.action", defaultMessage: "Put on a background" })
  return (
    <Hint content={disabledReason ?? label} wrapperClassName={wrapperClassName}>
      <button
        type="button"
        data-testid={testId}
        disabled={!!disabledReason}
        aria-label={label}
        onClick={(event) => {
          event.stopPropagation()
          onClick()
        }}
        className={cn("flex cursor-pointer items-center justify-center text-white disabled:cursor-not-allowed", className)}
      >
        <Frame className="size-3.5" aria-hidden />
      </button>
    </Hint>
  )
}
