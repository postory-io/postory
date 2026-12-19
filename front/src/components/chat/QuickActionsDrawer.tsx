"use client"

import { useIntl } from "react-intl"
import * as React from "react"
import {
  ResponsiveModal,
  ResponsiveModalContent,
  ResponsiveModalHeader,
  ResponsiveModalTitle,
} from "@/components/ui/responsive-modal"
import {
  RecreateAction,
  AddHookAction,
  AddCtaAction,
  TranslationsAction,
  EmojiAction,
  LengthAction,
} from "./quickActions"
import type { DropdownOption, LanguageItem, AIModelItem } from "@/types/reference"
import type { QuickActionId } from "@/config/quickActions"

interface QuickActionsDrawerProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  actionIds: QuickActionId[]
  translations: LanguageItem[]
  isLoading?: boolean
  onRegenerate?: () => void
  models?: AIModelItem[]
  onRegenerateWithModel?: (model: DropdownOption) => void
  onAddHook: () => void
  hookActive: boolean
  onAddCta: () => void
  ctaActive: boolean
  selectedTranslations: DropdownOption[]
  onToggleTranslation: (translation: DropdownOption, checked: boolean) => void
  onClearTranslations: () => void
  selectedEmoji: string | null
  onSelectEmoji: (value: string) => void
  onClearEmoji: () => void
  selectedLength: string | null
  onSelectLength: (value: string) => void
  onClearLength: () => void
  /** The longest post the chat's accounts take: the Length menu offers no longer one. */
  maxChars?: number | null
}

export function QuickActionsDrawer({
  open,
  onOpenChange,
  actionIds,
  translations,
  isLoading,
  onRegenerate,
  models,
  onRegenerateWithModel,
  onAddHook,
  hookActive,
  onAddCta,
  ctaActive,
  selectedTranslations,
  onToggleTranslation,
  onClearTranslations,
  selectedEmoji,
  onSelectEmoji,
  onClearEmoji,
  selectedLength,
  onSelectLength,
  onClearLength,
  maxChars,
}: QuickActionsDrawerProps) {
  const intl = useIntl()
  const handleRegenerate = React.useCallback(() => {
    onRegenerate?.()
    onOpenChange(false)
  }, [onRegenerate, onOpenChange])

  const handleAddHook = React.useCallback(() => {
    onAddHook()
    onOpenChange(false)
  }, [onAddHook, onOpenChange])

  const handleAddCta = React.useCallback(() => {
    onAddCta()
    onOpenChange(false)
  }, [onAddCta, onOpenChange])

  return (
    <ResponsiveModal open={open} onOpenChange={onOpenChange}>
      <ResponsiveModalContent>
        <ResponsiveModalHeader>
          <ResponsiveModalTitle>{intl.formatMessage({ id: "chat.quick.title", defaultMessage: "Quick Actions" })}</ResponsiveModalTitle>
        </ResponsiveModalHeader>

        <div className="mt-6 flex flex-col gap-6 overflow-y-auto overflow-x-hidden">
          <div className="grid grid-cols-2 gap-2 [&_button]:w-full">
            {actionIds.includes("recreate") && onRegenerate && (
              <RecreateAction
                onRegenerate={handleRegenerate}
                disabled={isLoading}
                models={models}
                onRegenerateWithModel={onRegenerateWithModel ? (model) => {
                  onRegenerateWithModel(model)
                  onOpenChange(false)
                } : undefined}
              />
            )}
            {actionIds.includes("translations") && (
              <TranslationsAction
                translations={translations}
                selectedTranslations={selectedTranslations}
                onToggle={onToggleTranslation}
                onClear={onClearTranslations}
                disabled={isLoading}
              />
            )}
            {actionIds.includes("emoji") && (
              <EmojiAction
                selectedEmoji={selectedEmoji}
                onSelect={onSelectEmoji}
                onClear={onClearEmoji}
                disabled={isLoading}
              />
            )}
            {actionIds.includes("length") && (
              <LengthAction
                selectedLength={selectedLength}
                onSelect={onSelectLength}
                onClear={onClearLength}
                disabled={isLoading}
                maxChars={maxChars}
              />
            )}
            {actionIds.includes("add-hook") && (
              <AddHookAction
                onAddHook={handleAddHook}
                active={hookActive}
                disabled={isLoading}
              />
            )}
            {actionIds.includes("add-cta") && (
              <AddCtaAction
                onAddCta={handleAddCta}
                active={ctaActive}
                disabled={isLoading}
              />
            )}
          </div>
        </div>
      </ResponsiveModalContent>
    </ResponsiveModal>
  )
}
