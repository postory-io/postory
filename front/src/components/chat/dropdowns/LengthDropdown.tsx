"use client"

import { useIntl } from "react-intl"
import { Scissors, ChevronDown, X } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  ResponsiveDropdown,
  ResponsiveDropdownContent,
  ResponsiveDropdownItem,
  ResponsiveDropdownClearButton,
  ResponsiveDropdownTrigger,
} from "@/components/ui/responsive-dropdown"
import { CUT_OPTIONS, CUT_OPTION_LABELS } from "@/config/quickActions"

interface LengthDropdownProps {
  selectedLength: string | null
  onSelect: (length: string | null) => void
  onClear?: () => void
  compact?: boolean
}

export function LengthDropdown({ selectedLength, onSelect, onClear, compact = false }: LengthDropdownProps) {
  const intl = useIntl()
  const lengthText = selectedLength
    ? intl.formatMessage({ id: "chat.toolbar.length_value", defaultMessage: "{count} sym" }, { count: selectedLength })
    : intl.formatMessage({ id: "chat.toolbar.length", defaultMessage: "Length" })
  return (
    <ResponsiveDropdown>
      <ResponsiveDropdownTrigger asChild>
        <Button variant={selectedLength ? "default" : "outline"} size="sm" className="gap-2 min-w-0" aria-label={compact ? lengthText : undefined}>
          <Scissors className="size-4 shrink-0" />
          {!compact && <span className="truncate">{lengthText}</span>}
          {onClear && selectedLength ? (
            <ResponsiveDropdownClearButton onClear={onClear}><X className="size-3 hover:text-foreground" /></ResponsiveDropdownClearButton>
          ) : !compact ? (
            <ChevronDown className="size-3 shrink-0" />
          ) : null}
        </Button>
      </ResponsiveDropdownTrigger>
      <ResponsiveDropdownContent title={intl.formatMessage({ id: "chat.toolbar.select_length", defaultMessage: "Select Length" })} align="start" className="w-56" onClear={onClear && selectedLength ? onClear : undefined}>
        {CUT_OPTIONS.map((opt) => (
          <ResponsiveDropdownItem
            key={opt.value}
            onClick={() => onSelect(selectedLength === opt.value ? null : opt.value)}
            selected={selectedLength === opt.value}
          >
            {CUT_OPTION_LABELS[opt.value] ? intl.formatMessage(CUT_OPTION_LABELS[opt.value]) : opt.label}
          </ResponsiveDropdownItem>
        ))}
      </ResponsiveDropdownContent>
    </ResponsiveDropdown>
  )
}
