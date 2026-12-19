"use client"

import { useMemo, useState } from "react"
import { RefreshCw } from "lucide-react"
import { useIntl } from "react-intl"
import { Hint, Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"
import {
  ResponsiveDropdown,
  ResponsiveDropdownTrigger,
  ResponsiveDropdownContent,
  ResponsiveDropdownItem,
  ResponsiveDropdownSub,
  ResponsiveDropdownSubTrigger,
  ResponsiveDropdownSubContent,
} from "@/components/ui/responsive-dropdown"
import { Button } from "@/components/ui/button"
import { getAiModelIcon } from "@/utils/referenceIcons"
import { isPickableModel } from "@/hooks/useChatInputState"
import { useModelMenu } from "@/hooks/useModelMenu"
import { MenuModelColumns } from "@/components/chat/modelSections"
import type { AIModelItem, DropdownOption } from "@/types/reference"

/** The card's Recreate hint: its name, or while the agent's turn runs why it is shut. */
function useRecreateHint(isProcessing: boolean, recreateLabel: string) {
  const { formatMessage } = useIntl()
  return isProcessing
    ? formatMessage({ id: "chat.attach.wait_for_agent", defaultMessage: "Available when the agent finishes" })
    : recreateLabel
}

/** The session card's "Recreate post" control: same model, or pick another — each puts its words in the composer. */
export function RegenerateDropdown({
  models,
  isProcessing,
  onRegenerate,
  onRegenerateWithModel,
}: {
  models: AIModelItem[]
  isProcessing: boolean
  onRegenerate: () => void
  onRegenerateWithModel: (model: DropdownOption) => void
}) {
  const [dropdownOpen, setDropdownOpen] = useState(false)
  const { formatMessage } = useIntl()
  const recreateLabel = formatMessage({ id: "post_studio.actions.recreate", defaultMessage: "Recreate post" })
  const hint = useRecreateHint(isProcessing, recreateLabel)
  const pickable = useMemo(() => models.filter(isPickableModel), [models])
  // With local subscription sections: the API models, then a section each; else the list as is.
  const menu = useModelMenu(pickable)

  return (
    <ResponsiveDropdown
      open={dropdownOpen}
      onOpenChange={(open) => {
        setDropdownOpen(open)
        menu.onOpenChange(open)
      }}
    >
      {/* A span carries the hint: a disabled button takes no pointer events (ResponsiveDropdownTrigger takes no `disabled` for Hint). */}
      <Tooltip open={dropdownOpen ? false : undefined}>
        <TooltipTrigger asChild>
          <span className="inline-flex" tabIndex={isProcessing ? 0 : undefined}>
            <ResponsiveDropdownTrigger asChild>
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label={recreateLabel}
                disabled={isProcessing}
                onClick={(e) => e.stopPropagation()}
                className={cn("text-muted-foreground hover:text-foreground", isProcessing && "pointer-events-none")}
              >
                <RefreshCw className="size-4" />
              </Button>
            </ResponsiveDropdownTrigger>
          </span>
        </TooltipTrigger>
        <TooltipContent>{hint}</TooltipContent>
      </Tooltip>
      {/* Its items put their words in the composer, focused: the focus stays there. */}
      <ResponsiveDropdownContent align="end" returnFocus={false}>
        <ResponsiveDropdownItem onClick={onRegenerate}>
          <span className="flex items-center gap-2">
            <RefreshCw className="size-4" />
            {formatMessage({ id: "chat.quick.recreate_menu", defaultMessage: "Recreate…" })}
          </span>
        </ResponsiveDropdownItem>
        <ResponsiveDropdownSub>
          <ResponsiveDropdownSubTrigger>
            {formatMessage({ id: "chat.quick.recreate_with", defaultMessage: "Recreate with…" })}
          </ResponsiveDropdownSubTrigger>
          <ResponsiveDropdownSubContent>
            {/* With subscription sections: they stand in a column right of the API models. */}
            <MenuModelColumns sections={menu.sections} itemLayout="spaced" onPick={(model) => onRegenerateWithModel(model)}>
              {menu.models.map((model) => {
                const ModelIcon = getAiModelIcon(model.slug)
                return (
                  <ResponsiveDropdownItem
                    key={model.slug}
                    onClick={() => onRegenerateWithModel({ slug: model.slug, name: model.name })}
                  >
                    <span className="flex items-center gap-2">
                      <ModelIcon className="size-4" />
                      {model.name}
                    </span>
                  </ResponsiveDropdownItem>
                )
              })}
            </MenuModelColumns>
          </ResponsiveDropdownSubContent>
        </ResponsiveDropdownSub>
      </ResponsiveDropdownContent>
    </ResponsiveDropdown>
  )
}

/**
 * The session card's regenerate slot: the model dropdown when there are models
 * to pick from, otherwise a single "Recreate post" button.
 */
export function RegenerateControl({
  models,
  isProcessing,
  onRegenerate,
  onRegenerateWithModel,
}: {
  models?: AIModelItem[]
  isProcessing: boolean
  onRegenerate: () => void
  onRegenerateWithModel?: (model: DropdownOption) => void
}) {
  const { formatMessage } = useIntl()
  const recreateLabel = formatMessage({ id: "post_studio.actions.recreate", defaultMessage: "Recreate post" })
  const hint = useRecreateHint(isProcessing, recreateLabel)
  return models?.length && onRegenerateWithModel ? (
    <RegenerateDropdown
      models={models}
      isProcessing={isProcessing}
      onRegenerate={onRegenerate}
      onRegenerateWithModel={onRegenerateWithModel}
    />
  ) : (
    <Hint content={hint}>
      <Button
        variant="ghost"
        size="icon-sm"
        aria-label={recreateLabel}
        disabled={isProcessing}
        onClick={(e) => {
          e.stopPropagation()
          onRegenerate()
        }}
        className="text-muted-foreground hover:text-foreground"
      >
        <RefreshCw className="size-4" />
      </Button>
    </Hint>
  )
}
