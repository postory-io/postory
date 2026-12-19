"use client"

import { useIntl } from "react-intl"
import { SmilePlus, X } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  ResponsiveDropdown,
  ResponsiveDropdownClearButton,
  ResponsiveDropdownContent,
  ResponsiveDropdownItem,
  ResponsiveDropdownTrigger,
} from "@/components/ui/responsive-dropdown"
import { EMOJI_OPTION_LABELS, SIMPLE_EMOJI_OPTIONS } from "@/config/quickActions"

interface EmojiActionProps {
  selectedEmoji: string | null
  onSelect: (value: string) => void
  onClear: () => void
  disabled?: boolean
}

export function EmojiAction({ selectedEmoji, onSelect, onClear, disabled }: EmojiActionProps) {
  const intl = useIntl()
  const label = intl.formatMessage({ id: "chat.quick.emoji", defaultMessage: "Emoji" })
  return (
    <ResponsiveDropdown>
      <ResponsiveDropdownTrigger asChild>
        <Button variant={selectedEmoji ? "default" : "outline"} size="sm" className="gap-2" disabled={disabled} aria-label={label}>
          <SmilePlus className="size-4" />
          <span>{label}</span>
          {selectedEmoji && (
            <ResponsiveDropdownClearButton onClear={onClear}>
              <X className="size-4 hover:text-foreground" />
            </ResponsiveDropdownClearButton>
          )}
        </Button>
      </ResponsiveDropdownTrigger>
      <ResponsiveDropdownContent title={intl.formatMessage({ id: "chat.quick.add_emoji", defaultMessage: "Add emoji" })} align="start" className="w-48" onClear={selectedEmoji ? onClear : undefined}>
        {SIMPLE_EMOJI_OPTIONS.map((option) => (
          <ResponsiveDropdownItem
            key={option.value}
            selected={selectedEmoji === option.value}
            onClick={() => onSelect(option.value)}
          >
            {EMOJI_OPTION_LABELS[option.value] ? intl.formatMessage(EMOJI_OPTION_LABELS[option.value]) : option.label}
          </ResponsiveDropdownItem>
        ))}
      </ResponsiveDropdownContent>
    </ResponsiveDropdown>
  )
}
