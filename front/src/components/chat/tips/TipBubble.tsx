"use client"

import { X } from "lucide-react"
import { useIntl } from "react-intl"
import { useNetworks } from "@/contexts/NetworksContext"
import { cn } from "@/lib/utils"
import type { TipDefinition } from "./tipDefinitions"

interface TipBubbleProps {
  tip: TipDefinition
  onDismiss: () => void
}

export function TipBubble({ tip, onDismiss }: TipBubbleProps) {
  const intl = useIntl()
  const dismissLabel = intl.formatMessage({ id: "chat_tips.dismiss", defaultMessage: "Dismiss tip" })
  // "X, Threads … or Facebook": the networks this user may post to, from their catalog.
  const catalog = useNetworks()
  const networks = intl.formatList(
    (catalog?.networks ?? []).filter((network) => !network.paused)
      .sort((a, b) => a.order - b.order).map((network) => network.name),
    { type: "disjunction" },
  )

  return (
    <div className="flex w-full justify-start">
      <div
        className={cn(
          "md:max-w-[88%] px-4 py-3",
          "rounded-xl border border-line2 bg-panel",
        )}
      >
        <div className="flex items-start gap-3">
          <div className="flex-1 min-w-0">
            <p className="text-sm text-foreground mt-1">
              <span className="text-[11px] text-spot-text">
                {intl.formatMessage({ id: "chat_tips.label", defaultMessage: "TIP:" })}
              </span>{" "}
              {intl.formatMessage(tip.content.text, tip.content.text.values?.networks ? { networks } : undefined)}
              {tip.content.link && (
                <>
                  {" "}
                  <a
                    href={tip.content.link.href}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-spot-text hover:text-spot-text/80 hover:underline"
                  >
                    {intl.formatMessage(tip.content.link.label)}{" "}<span className="arw-in" aria-hidden="true">→</span>
                  </a>
                </>
              )}
            </p>
            {tip.content.image && (
              <img
                src={tip.content.image}
                alt=""
                className="mt-2 max-w-full h-auto rounded-xl border border-line2"
              />
            )}
          </div>
          <button
            type="button"
            onClick={onDismiss}
            className="tap-target shrink-0 p-0.5 hover:bg-muted text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
            aria-label={dismissLabel}
          >
            <X className="size-3.5" />
          </button>
        </div>
      </div>
    </div>
  )
}
