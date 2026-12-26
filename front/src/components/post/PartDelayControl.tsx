"use client"

import { useState } from "react"
import { Clock, X } from "lucide-react"
import { useIntl } from "react-intl"
import { cn } from "@/lib/utils"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { Input } from "@/components/ui/input"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import {
  PART_DELAY_PRESETS,
  MAX_PART_DELAY_SECONDS,
  delayFromMinutes,
} from "@/lib/partDelay"
import { useFormatDelay } from "./useFormatDelay"

interface PartDelayControlProps {
  /** Seconds to wait; null = straight after. */
  value: number | null
  onChange: (seconds: number | null) => void
  disabled?: boolean
  /** What the wait is before ("part 2", "the first comment"), for the label. */
  label: string
  /** "rail": a part card's clock icon, the wait as a short badge ("5m") once set. */
  variant?: "chip" | "rail"
  className?: string
}

/**
 * The compact "+ wait" between thread parts: presets 1m/5m/15m/1h, a custom
 * number of minutes (up to 2 h) and "no wait". Set, it reads "Wait 5 min".
 */
export function PartDelayControl({ value, onChange, disabled, label, variant = "chip", className }: PartDelayControlProps) {
  const { formatMessage } = useIntl()
  const formatDelay = useFormatDelay()
  const [open, setOpen] = useState(false)
  const [custom, setCustom] = useState("")
  const customSeconds = delayFromMinutes(custom)

  const choose = (seconds: number | null) => {
    onChange(seconds)
    setOpen(false)
    setCustom("")
  }

  const trigger = value
    ? formatMessage({ id: "composer.delay.set", defaultMessage: "Wait {delay}" }, { delay: formatDelay(value) })
    : formatMessage({ id: "composer.delay.add", defaultMessage: "+ wait" })

  const aria = formatMessage({ id: "composer.delay.aria", defaultMessage: "Wait before {target}" }, { target: label })

  return (
    <Popover open={open} onOpenChange={setOpen}>
      {variant === "rail" ? (
        <Tooltip>
          <TooltipTrigger asChild>
            <PopoverTrigger asChild>
              <button
                type="button"
                disabled={disabled}
                data-testid="part-delay-trigger"
                data-set={value ? "true" : undefined}
                aria-label={value
                  ? formatMessage({ id: "composer.delay.aria_set", defaultMessage: "Wait before {target}: {delay}" }, { target: label, delay: formatDelay(value) })
                  : aria}
                className={cn(
                  "tap-target inline-flex min-h-8 min-w-8 flex-col items-center justify-center gap-0.5 rounded-lg px-1 py-1 transition-colors cursor-pointer outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:cursor-default disabled:opacity-50",
                  "@max-[30rem]/part:flex-row @max-[30rem]/part:gap-1",
                  value ? "bg-spot/10 text-spot-text hover:bg-spot/15" : "text-muted-foreground hover:bg-muted hover:text-foreground",
                  className,
                )}
              >
                <Clock className="size-4" aria-hidden="true" />
                {value ? <span className="text-[11px] font-medium leading-none tabular-nums">{formatDelay(value, true)}</span> : null}
              </button>
            </PopoverTrigger>
          </TooltipTrigger>
          <TooltipContent>
            {value
              ? formatMessage({ id: "composer.delay.set", defaultMessage: "Wait {delay}" }, { delay: formatDelay(value) })
              : aria}
          </TooltipContent>
        </Tooltip>
      ) : (
      <PopoverTrigger asChild>
        <button
          type="button"
          disabled={disabled}
          data-testid="part-delay-trigger"
          aria-label={aria}
          className={cn(
            "tap-target inline-flex h-5 items-center gap-1 rounded-md px-1.5 text-[11px] transition-colors cursor-pointer disabled:cursor-default disabled:opacity-50",
            value
              ? "bg-spot/10 text-spot-text hover:bg-spot/15"
              : "text-muted-foreground hover:bg-muted hover:text-foreground",
            className,
          )}
        >
          <Clock className="size-3" />
          {trigger}
        </button>
      </PopoverTrigger>
      )}
      <PopoverContent align={variant === "rail" ? "end" : "start"} className="w-56 p-2" data-testid="part-delay-menu">
        <div className="grid grid-cols-4 gap-1">
          {PART_DELAY_PRESETS.map((seconds) => (
            <button
              key={seconds}
              type="button"
              onClick={() => choose(seconds)}
              data-testid={`part-delay-preset-${seconds}`}
              className={cn(
                "h-7 rounded-md border text-xs tabular-nums pointer-coarse:h-11 transition-colors cursor-pointer",
                value === seconds
                  ? "border-spot-text bg-spot/10 text-spot-text"
                  : "border-border hover:bg-muted",
              )}
            >
              {formatDelay(seconds, true)}
            </button>
          ))}
        </div>
        <form
          className="mt-2 flex items-center gap-1"
          onSubmit={(e) => {
            e.preventDefault()
            if (customSeconds !== null) choose(customSeconds)
          }}
        >
          <Input
            inputMode="numeric"
            value={custom}
            onChange={(e) => setCustom(e.target.value)}
            placeholder={formatMessage({ id: "composer.delay.custom_placeholder", defaultMessage: "Minutes" })}
            aria-label={formatMessage(
              { id: "composer.delay.custom_aria", defaultMessage: "Custom wait in minutes, up to {max}" },
              { max: MAX_PART_DELAY_SECONDS / 60 },
            )}
            data-testid="part-delay-custom"
            className="h-7 text-xs pointer-coarse:h-11"
          />
          <button
            type="submit"
            disabled={customSeconds === null}
            className="h-7 shrink-0 rounded-md border border-border px-2 text-xs pointer-coarse:h-11 pointer-coarse:px-3 transition-colors hover:bg-muted cursor-pointer disabled:cursor-default disabled:opacity-50"
          >
            {formatMessage({ id: "composer.delay.custom_set", defaultMessage: "Set" })}
          </button>
        </form>
        {custom !== "" && customSeconds === null && (
          <p className="mt-1 text-[11px] text-muted-foreground">
            {formatMessage(
              { id: "composer.delay.custom_range", defaultMessage: "1 to {max} minutes" },
              { max: MAX_PART_DELAY_SECONDS / 60 },
            )}
          </p>
        )}
        {value !== null && (
          <button
            type="button"
            onClick={() => choose(null)}
            data-testid="part-delay-clear"
            className="mt-2 inline-flex w-full items-center gap-1 rounded-md px-1.5 py-1 text-xs pointer-coarse:min-h-11 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground cursor-pointer"
          >
            <X className="size-3" />
            {formatMessage({ id: "composer.delay.clear", defaultMessage: "No wait" })}
          </button>
        )}
      </PopoverContent>
    </Popover>
  )
}
