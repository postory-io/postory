"use client"

import * as React from "react"
import { useIntl } from "react-intl"
import { useOverflowLayout } from "@/hooks/useOverflowLayout"
import { IsMobileOverrideProvider } from "@/hooks/useIsMobile"
import { getQuickActionsForMode } from "@/config/quickActions"
import type { QuickActionId } from "@/config/quickActions"
import { MoreButton } from "./MoreButton"
import {
  RecreateAction,
  AddHookAction,
  AddCtaAction,
  TranslationsAction,
  EmojiAction,
  LengthAction,
} from "./quickActions"
import type { LanguageItem, DropdownOption, AIModelItem } from "@/types/reference"

interface QuickActionsBarProps {
  modeSlug: string | null
  translations: LanguageItem[]
  isLoading?: boolean
  // Recreate (none: no Recreate action)
  onRegenerate?: () => void
  models?: AIModelItem[]
  onRegenerateWithModel?: (model: DropdownOption) => void
  // Add Hook
  onAddHook: () => void
  hookActive: boolean
  // Add CTA
  onAddCta: () => void
  ctaActive: boolean
  // Translations
  selectedTranslations: DropdownOption[]
  onToggleTranslation: (translation: DropdownOption, checked: boolean) => void
  onClearTranslations: () => void
  // Emoji
  selectedEmoji: string | null
  onSelectEmoji: (value: string) => void
  onClearEmoji: () => void
  // Length
  selectedLength: string | null
  onSelectLength: (value: string) => void
  onClearLength: () => void
  /** The longest post the chat's accounts take: the Length menu offers no longer one. */
  maxChars?: number | null
  // Drawer control (lifted to parent)
  onMoreButtonClick: () => void
}

export function QuickActionsBar({
  modeSlug,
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
  onMoreButtonClick,
}: QuickActionsBarProps) {
  const intl = useIntl()
  const moreLabel = intl.formatMessage({ id: "chat.quick.title", defaultMessage: "Quick Actions" })
  const actionIds = React.useMemo(
    () => getQuickActionsForMode(modeSlug),
    [modeSlug]
  )

  const {
    containerRef,
    measureMoreRef,
    setItemRef,
    visibleIds,
    showMore,
  } = useOverflowLayout({
    fixedIds: [],
    overflowIds: actionIds,
  })

  const renderAction = React.useCallback(
    (id: QuickActionId) => {
      switch (id) {
        case "recreate":
          return onRegenerate ? (
            <RecreateAction
              onRegenerate={onRegenerate}
              disabled={isLoading}
              models={models}
              onRegenerateWithModel={onRegenerateWithModel}
            />
          ) : null
        case "add-hook":
          return (
            <AddHookAction
              onAddHook={onAddHook}
              active={hookActive}
              disabled={isLoading}
            />
          )
        case "add-cta":
          return (
            <AddCtaAction
              onAddCta={onAddCta}
              active={ctaActive}
              disabled={isLoading}
            />
          )
        case "translations":
          return (
            <TranslationsAction
              translations={translations}
              selectedTranslations={selectedTranslations}
              onToggle={onToggleTranslation}
              onClear={onClearTranslations}
              disabled={isLoading}
            />
          )
        case "emoji":
          return (
            <EmojiAction
              selectedEmoji={selectedEmoji}
              onSelect={onSelectEmoji}
              onClear={onClearEmoji}
              disabled={isLoading}
            />
          )
        case "length":
          return (
            <LengthAction
              selectedLength={selectedLength}
              onSelect={onSelectLength}
              onClear={onClearLength}
              disabled={isLoading}
              maxChars={maxChars}
            />
          )
        default:
          return null
      }
    },
    [
      onRegenerate,
      models,
      onRegenerateWithModel,
      onAddHook,
      hookActive,
      onAddCta,
      ctaActive,
      isLoading,
      translations,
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
    ]
  )

  return (
    <>
      <div ref={containerRef} className="flex flex-nowrap items-center justify-start gap-2 overflow-hidden">
        {visibleIds.map((id) => (
          <div key={id} className="shrink-0">
            {renderAction(id as QuickActionId)}
          </div>
        ))}

        {showMore && (
          <div className="shrink-0">
            <MoreButton onClick={onMoreButtonClick} disabled={isLoading} label={moreLabel} />
          </div>
        )}
      </div>

      {/* Hidden measurement row for pixel-accurate overflow calculations */}
      <IsMobileOverrideProvider value={false}>
        <div
          aria-hidden="true"
          inert
          className="pointer-events-none invisible absolute -left-[9999px] top-0 flex items-center gap-2"
        >
          {actionIds.map((id) => (
            <div
              key={`measure-${id}`}
              ref={(node) => setItemRef(id, node)}
              className="shrink-0"
            >
              {renderAction(id)}
            </div>
          ))}
          <div ref={measureMoreRef} className="shrink-0">
            <MoreButton onClick={() => {}} disabled={isLoading} label={moreLabel} />
          </div>
        </div>
      </IsMobileOverrideProvider>
    </>
  )
}
