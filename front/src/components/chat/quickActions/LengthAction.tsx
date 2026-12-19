"use client"

import { useIntl } from "react-intl"
import { Scissors, X } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  ResponsiveDropdown,
  ResponsiveDropdownClearButton,
  ResponsiveDropdownContent,
  ResponsiveDropdownItem,
  ResponsiveDropdownTrigger,
} from "@/components/ui/responsive-dropdown"
import { CUT_OPTION_LABELS } from "@/config/quickActions"
import { lengthOptionsFor } from "./lengthOptions"

interface LengthActionProps {
  selectedLength: string | null
  onSelect: (value: string) => void
  onClear: () => void
  disabled?: boolean
  /** The longest post the chat's accounts take (`chatMaxChars`): longer lengths are not offered. */
  maxChars?: number | null
}

export function LengthAction({ selectedLength, onSelect, onClear, disabled, maxChars }: LengthActionProps) {
  const intl = useIntl()
  const label = intl.formatMessage({ id: "chat.quick.set_length", defaultMessage: "Shorten to" })
  return (
    <ResponsiveDropdown>
      <ResponsiveDropdownTrigger asChild>
        <Button variant={selectedLength ? "default" : "outline"} size="sm" className="gap-2" disabled={disabled} aria-label={label}>
          <Scissors className="size-4" />
          <span>{label}</span>
          {selectedLength && (
            <ResponsiveDropdownClearButton onClear={onClear}>
              <X className="size-4 hover:text-foreground" />
            </ResponsiveDropdownClearButton>
          )}
        </Button>
      </ResponsiveDropdownTrigger>
      <ResponsiveDropdownContent title={label} align="start" className="w-56 max-h-64 overflow-y-auto" onClear={selectedLength ? onClear : undefined}>
        {lengthOptionsFor(maxChars).map((opt) => (
          <ResponsiveDropdownItem
            key={opt.value}
            selected={selectedLength === opt.value}
            onClick={() => onSelect(opt.value)}
          >
            {CUT_OPTION_LABELS[opt.value] ? intl.formatMessage(CUT_OPTION_LABELS[opt.value]) : opt.label}
          </ResponsiveDropdownItem>
        ))}
      </ResponsiveDropdownContent>
    </ResponsiveDropdown>
  )
}
