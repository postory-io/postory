"use client"

import { useState } from "react"
import { useIntl } from "react-intl"

import { TOOL_ICON, TOOL_PILL } from "@/components/chat/composer/glass"
import { ElementsIcon } from "@/components/layout/app-nav"
import { Hint } from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"

import { ElementsGallery, type ElementPanelProps } from "./ElementsGallery"

/**
 * The composer's labelled Elements control beside Skills (plan decision 7): how many the
 * text names; a click opens the gallery. The Generate image and video windows wear it too.
 */
export function ElementsControl({ hint, iconOnly = false, ...props }: ElementPanelProps & { hint?: string; iconOnly?: boolean }) {
  const intl = useIntl()
  const [open, setOpen] = useState(false)
  const count = new Set(props.chosenIds).size
  const name = intl.formatMessage({ id: "settings.tabs.elements", defaultMessage: "Elements" })
  const label = count > 0 ? intl.formatMessage({ id: "elements.control.label_count", defaultMessage: "Elements: {count} in this message" }, { count }) : name

  return (
    <>
      <Hint
        content={iconOnly ? label : hint ?? intl.formatMessage({ id: "elements.control.hint", defaultMessage: "Your characters, products, places, brand and texts" })}
        tapToOpen={false}
      >
        <button
          type="button"
          aria-label={label}
          aria-haspopup="dialog"
          aria-expanded={open}
          onClick={() => setOpen(true)}
          data-testid="composer-elements"
          className={iconOnly ? TOOL_ICON : cn(TOOL_PILL, "pr-3 max-sm:gap-1 max-sm:px-2")}
        >
          {iconOnly ? (
            // Icon only (the chat composer): its name in the tooltip; a count in a small badge.
            <span className="relative inline-flex">
              <ElementsIcon className="size-[18px]" aria-hidden />
              {count > 0 && (
                <span className="absolute -right-2 -top-1.5 inline-flex h-3.5 min-w-3.5 items-center justify-center rounded-full bg-seg-on px-0.5 text-[10px] font-semibold tabular-nums leading-none text-ink">
                  {count}
                </span>
              )}
            </span>
          ) : (
            <>
              <ElementsIcon className="size-4 shrink-0" aria-hidden />
              <span>{name}</span>
              {count > 0 && (
                <span className="inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-seg-on px-1 text-[11px] font-semibold tabular-nums text-ink">
                  {count}
                </span>
              )}
            </>
          )}
        </button>
      </Hint>
      <ElementsGallery open={open} onOpenChange={setOpen} {...props} />
    </>
  )
}
