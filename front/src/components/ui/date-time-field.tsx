"use client"

import * as React from "react"
import { CalendarDays } from "lucide-react"
import { format, isValid, parseISO } from "date-fns"
import { useDayPickerLocale } from "@/lib/useDayPickerLocale"
import { useIntl } from "react-intl"

import { Button } from "@/components/ui/button"
import { Calendar } from "@/components/ui/calendar"
import { Input } from "@/components/ui/input"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { cn } from "@/lib/utils"

/** The browser's own picker button: hidden, so no native menu ever opens (one look everywhere). */
const NO_NATIVE_PICKER = "[&::-webkit-calendar-picker-indicator]:hidden [&::-webkit-calendar-picker-indicator]:appearance-none"

type FieldProps = Omit<React.ComponentProps<"input">, "type" | "value" | "onChange"> & {
  /** `yyyy-MM-dd` for a date, `HH:mm` for a time; "" when unset. */
  value: string
  onValueChange: (value: string) => void
}

function day(value: string | number | undefined): Date | undefined {
  if (typeof value !== "string" || !value) return undefined
  const date = parseISO(value)
  return isValid(date) ? date : undefined
}

/**
 * A date the app's way: the typed field (the app's Input) and our Calendar in
 * a popover from its icon, never the browser's date menu.
 */
function DateField({ value, onValueChange, min, max, disabled, className, ...props }: FieldProps) {
  const intl = useIntl()
  const calendarLocale = useDayPickerLocale()
  const [open, setOpen] = React.useState(false)
  const selected = day(value)
  const from = day(min as string | undefined)
  const to = day(max as string | undefined)
  return (
    <div className={cn("relative flex min-w-0 items-center", className)} data-slot="date-field">
      <Input
        type="date"
        value={value}
        min={min}
        max={max}
        disabled={disabled}
        onChange={(event) => onValueChange(event.target.value)}
        className={cn("h-9 pr-9 pl-3", NO_NATIVE_PICKER)}
        {...props}
      />
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            disabled={disabled}
            aria-label={intl.formatMessage({ id: "ui.date_field.pick", defaultMessage: "Pick a date" })}
            className="absolute right-1 size-7 text-muted-foreground hover:text-foreground"
          >
            <CalendarDays className="size-4" />
          </Button>
        </PopoverTrigger>
        <PopoverContent align="end" className="max-h-(--radix-popover-content-available-height) w-auto overflow-y-auto p-0" data-testid="date-field-calendar">
          <Calendar
            mode="single"
            selected={selected}
            defaultMonth={selected ?? from ?? new Date()}
            onSelect={(picked) => {
              if (!picked) return
              onValueChange(format(picked, "yyyy-MM-dd"))
              setOpen(false)
            }}
            disabled={[...(from ? [{ before: from }] : []), ...(to ? [{ after: to }] : [])]}
            weekStartsOn={1}
            locale={calendarLocale}
          />
        </PopoverContent>
      </Popover>
    </div>
  )
}

/** A time the app's way: the app's Input, typed, with no browser time menu. */
function TimeField({ value, onValueChange, className, ...props }: FieldProps) {
  return (
    <Input
      type="time"
      value={value}
      onChange={(event) => onValueChange(event.target.value)}
      className={cn("h-9 px-3", NO_NATIVE_PICKER, className)}
      data-slot="time-field"
      {...props}
    />
  )
}

export { DateField, TimeField }
