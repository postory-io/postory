"use client"

import { useIntl } from "react-intl"
import { Languages, X } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  ResponsiveDropdown,
  ResponsiveDropdownCheckboxItem,
  ResponsiveDropdownClearButton,
  ResponsiveDropdownContent,
  ResponsiveDropdownTrigger,
} from "@/components/ui/responsive-dropdown"
import type { LanguageItem } from "@/types/reference"
import type { DropdownOption } from "@/types/reference"
import { languageDisplayName } from "@/utils/languageName"

interface TranslationsActionProps {
  translations: LanguageItem[]
  selectedTranslations: DropdownOption[]
  onToggle: (translation: DropdownOption, checked: boolean) => void
  onClear: () => void
  disabled?: boolean
}

export function TranslationsAction({
  translations,
  selectedTranslations,
  onToggle,
  onClear,
  disabled,
}: TranslationsActionProps) {
  const intl = useIntl()
  const label = intl.formatMessage({ id: "chat.quick.translate", defaultMessage: "Translate" })
  if (translations.length === 0) return null

  const hasSelection = selectedTranslations.length > 0

  return (
    <ResponsiveDropdown multiSelect>
      <ResponsiveDropdownTrigger asChild>
        <Button variant={hasSelection ? "default" : "outline"} size="sm" className="gap-2" disabled={disabled} aria-label={label}>
          <Languages className="size-4" />
          <span>{label}</span>
          {hasSelection && (
            <ResponsiveDropdownClearButton onClear={onClear}>
              <X className="size-4 hover:text-foreground" />
            </ResponsiveDropdownClearButton>
          )}
        </Button>
      </ResponsiveDropdownTrigger>
      <ResponsiveDropdownContent title={intl.formatMessage({ id: "chat.quick.select_translations", defaultMessage: "Select Translations" })} align="start" className="w-56 max-h-64 overflow-y-auto" onClear={hasSelection ? onClear : undefined}>
        {translations.map((lang) => (
          <ResponsiveDropdownCheckboxItem
            key={lang.id}
            checked={selectedTranslations.some((t) => t.slug === lang.slug)}
            onCheckedChange={(checked) => onToggle({ slug: lang.slug, name: lang.name }, checked)}
          >
            {languageDisplayName(intl, lang.slug, lang.name)}
          </ResponsiveDropdownCheckboxItem>
        ))}
      </ResponsiveDropdownContent>
    </ResponsiveDropdown>
  )
}
