"use client"

import { useIntl } from "react-intl"
import { Globe, ChevronDown, X } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  ResponsiveDropdown,
  ResponsiveDropdownCheckboxItem,
  ResponsiveDropdownClearButton,
  ResponsiveDropdownContent,
  ResponsiveDropdownTrigger,
} from "@/components/ui/responsive-dropdown"
import type { LanguageItem, DropdownOption } from "@/types/reference"
import { languageDisplayName } from "@/utils/languageName"

const MAX_LANGUAGES = 5

interface LanguageDropdownProps {
  languages: LanguageItem[]
  selectedLanguages: DropdownOption[]
  onToggleLanguage: (language: DropdownOption, checked: boolean) => void
  onClear?: () => void
  compact?: boolean
}

export function LanguageDropdown({
  languages,
  selectedLanguages,
  onToggleLanguage,
  onClear,
  compact = false,
}: LanguageDropdownProps) {
  const intl = useIntl()
  const isSelected = (slug: string) => selectedLanguages.some(l => l.slug === slug)
  const isMaxReached = selectedLanguages.length >= MAX_LANGUAGES

  // Display logic: show language name if 1 selected, "N languages" if multiple.
  // The option keeps the backend's English name (what the agent is sent).
  const displayText = selectedLanguages.length === 1
    ? languageDisplayName(intl, selectedLanguages[0].slug, selectedLanguages[0].name)
    : selectedLanguages.length > 1
      ? intl.formatMessage(
          { id: "chat.toolbar.languages_count", defaultMessage: "{count} languages" },
          { count: selectedLanguages.length },
        )
      : intl.formatMessage({ id: "chat.toolbar.language", defaultMessage: "Language" })

  return (
    <ResponsiveDropdown multiSelect>
      <ResponsiveDropdownTrigger asChild>
        <Button variant={selectedLanguages.length > 0 ? "default" : "outline"} size="sm" className="gap-2 min-w-0" aria-label={compact ? displayText : undefined}>
          <Globe className="size-4 shrink-0" />
          {!compact && <span className="truncate">{displayText}</span>}
          {onClear && selectedLanguages.length > 0 ? (
            <ResponsiveDropdownClearButton onClear={onClear}><X className="size-3 hover:text-foreground" /></ResponsiveDropdownClearButton>
          ) : !compact ? (
            <ChevronDown className="size-3 shrink-0" />
          ) : null}
        </Button>
      </ResponsiveDropdownTrigger>
      <ResponsiveDropdownContent title={intl.formatMessage(
        { id: "chat.toolbar.select_languages", defaultMessage: "Select Languages (max {max})" },
        { max: MAX_LANGUAGES },
      )} align="start" className="max-h-64 overflow-y-auto" onClear={onClear && selectedLanguages.length > 0 ? onClear : undefined}>
        {languages.map((lang) => {
          const checked = isSelected(lang.slug)
          const disabled = !checked && isMaxReached

          return (
            <ResponsiveDropdownCheckboxItem
              key={lang.id}
              checked={checked}
              disabled={disabled}
              onCheckedChange={(checkedState) => onToggleLanguage({ slug: lang.slug, name: lang.name }, checkedState)}
            >
              {languageDisplayName(intl, lang.slug, lang.name)}
            </ResponsiveDropdownCheckboxItem>
          )
        })}
      </ResponsiveDropdownContent>
    </ResponsiveDropdown>
  )
}
