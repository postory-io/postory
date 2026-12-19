"use client"

import { useMemo } from "react"
import { useIntl } from "react-intl"
import { RefreshCw, ChevronDown } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  ResponsiveDropdown,
  ResponsiveDropdownTrigger,
  ResponsiveDropdownContent,
  ResponsiveDropdownItem,
  ResponsiveDropdownSub,
  ResponsiveDropdownSubTrigger,
  ResponsiveDropdownSubContent,
} from "@/components/ui/responsive-dropdown"
import { getAiModelIcon } from "@/utils/referenceIcons"
import { isPickableModel } from "@/hooks/useChatInputState"
import { useModelMenu } from "@/hooks/useModelMenu"
import { MenuModelColumns } from "@/components/chat/modelSections"
import type { AIModelItem, DropdownOption } from "@/types/reference"

interface RecreateActionProps {
  onRegenerate: () => void
  disabled?: boolean
  models?: AIModelItem[]
  onRegenerateWithModel?: (model: DropdownOption) => void
}

export function RecreateAction({ onRegenerate, disabled, models, onRegenerateWithModel }: RecreateActionProps) {
  const intl = useIntl()
  const recreateText = intl.formatMessage({ id: "chat.quick.recreate", defaultMessage: "Recreate" })
  const recreateMenu = intl.formatMessage({ id: "chat.quick.recreate_menu", defaultMessage: "Recreate…" })
  const pickable = useMemo(() => (models ?? []).filter(isPickableModel), [models])
  // With local subscription sections: the API models, then a section each; else the list as is.
  const menu = useModelMenu(pickable)
  if (!models?.length || !onRegenerateWithModel) {
    return (
      <Button
        variant="outline"
        size="sm"
        className="gap-2"
        aria-label={recreateText}
        onClick={onRegenerate}
        disabled={disabled}
      >
        <RefreshCw className="size-4" />
        <span>{recreateText}</span>
      </Button>
    )
  }

  return (
    <ResponsiveDropdown onOpenChange={menu.onOpenChange}>
      <ResponsiveDropdownTrigger asChild>
        <Button
          variant="outline"
          size="sm"
          className="gap-2"
          aria-label={recreateText}
          disabled={disabled}
        >
          <RefreshCw className="size-4" />
          <span>{recreateText}</span>
          <ChevronDown className="size-3" />
        </Button>
      </ResponsiveDropdownTrigger>
      <ResponsiveDropdownContent returnFocus={false}>
        <ResponsiveDropdownItem onClick={onRegenerate}>
          <span className="flex items-center gap-2">
            <RefreshCw className="size-4" />
            {recreateMenu}
          </span>
        </ResponsiveDropdownItem>
        <ResponsiveDropdownSub>
          <ResponsiveDropdownSubTrigger>
            {intl.formatMessage({ id: "chat.quick.recreate_with", defaultMessage: "Recreate with…" })}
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
