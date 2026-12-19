"use client"

import { createElement } from "react"
import { useIntl } from "react-intl"
import { ChevronDown } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  ResponsiveDropdown,
  ResponsiveDropdownContent,
  ResponsiveDropdownItem,
  ResponsiveDropdownTrigger,
} from "@/components/ui/responsive-dropdown"
import type { AIModelItem, ModelOption } from "@/types/reference"
import { getAiModelIcon } from "@/utils/referenceIcons"
import { isPickableModel } from "@/hooks/useChatInputState"
import { useModelMenu } from "@/hooks/useModelMenu"
import { MenuModelColumns, NotReadyDot, useSubscriptionTriggerName } from "@/components/chat/modelSections"

interface ModelDropdownProps {
  models: AIModelItem[]
  selectedModel: ModelOption | null
  onSelectModel: (model: ModelOption) => void
  variant?: "default" | "ghost"
}

export function ModelDropdown({ models, selectedModel, onSelectModel, variant = "default" }: ModelDropdownProps) {
  const intl = useIntl()
  const availableModels = models.filter(isPickableModel)
  // With local subscription sections: the API models, then a section each; else the list as is.
  const menu = useModelMenu(availableModels)
  const subscription = useSubscriptionTriggerName(menu.labelFor(selectedModel?.slug))
  const selectedName = subscription?.text ?? models.find(m => m.slug === selectedModel?.slug)?.name ?? selectedModel?.name
  const SelectedIcon = selectedModel ? getAiModelIcon(selectedModel.slug) : null
  const isGhost = variant === "ghost"

  return (
    <ResponsiveDropdown onOpenChange={menu.onOpenChange}>
      <ResponsiveDropdownTrigger asChild>
        <Button
          variant={isGhost ? "ghost" : "outline"}
          size="sm"
          className={isGhost ? "text-black dark:text-white hover:text-foreground gap-1 min-w-0" : "gap-2 min-w-0"}
          {...(subscription ? { "aria-label": subscription.name, title: subscription.name } : {})}
        >
          {SelectedIcon && (subscription ? (
            <span className="relative flex shrink-0">
              {createElement(SelectedIcon, { className: "size-4 shrink-0" })}
              {!subscription.ready && <NotReadyDot />}
            </span>
          ) : createElement(SelectedIcon, { className: "size-4 shrink-0" }))}
          <span className="truncate">{selectedName ?? intl.formatMessage({ id: "chat.toolbar.model", defaultMessage: "Model" })}</span>
          <ChevronDown className={isGhost ? "size-4 shrink-0" : "size-3 shrink-0"} strokeWidth={isGhost ? 1.5 : undefined} />
        </Button>
      </ResponsiveDropdownTrigger>
      <ResponsiveDropdownContent title={intl.formatMessage({ id: "chat.toolbar.select_model", defaultMessage: "Select Model" })} align={isGhost ? "end" : "start"}>
        {/* With subscription sections: they stand in a column right of the API models. */}
        <MenuModelColumns
          sections={menu.sections}
          selectedSlug={selectedModel?.slug}
          onPick={(model) => onSelectModel({ ...model, picked: true })}
        >
          {menu.models.map((model) => {
            const Icon = getAiModelIcon(model.slug)
            return (
              <ResponsiveDropdownItem
                key={model.id}
                // A choice here is the user's pick, unlike the composer's default.
                onClick={() => onSelectModel({ slug: model.slug, name: model.name, picked: true })}
                selected={selectedModel?.slug === model.slug}
              >
                <Icon className="size-4 mr-2 shrink-0" />
                {model.name}
              </ResponsiveDropdownItem>
            )
          })}
        </MenuModelColumns>
      </ResponsiveDropdownContent>
    </ResponsiveDropdown>
  )
}
