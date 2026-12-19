"use client"

import { useIntl } from "react-intl"

import { networkName } from "@/lib/capabilities"
import { cn } from "@/lib/utils"

/**
 * The one line for a shared post of several parts on networks that post one part:
 * on such a network's tab (`platforms` its one) "only part 1 goes out here"; on the shared tab
 * (`shared`) which networks take part 1 only. Information, never a block: the composer and the
 * Studio card show it alike.
 */
export function OnePartNote({ platforms, shared = false, className }: {
  platforms: (string | null | undefined)[]
  shared?: boolean
  className?: string
}) {
  const { formatMessage, formatList } = useIntl()
  const names = [...new Set(platforms.map((platform) => networkName(platform)))]
  if (names.length === 0) return null
  return (
    <p role="status" data-testid="one-part-note" className={cn("text-xs text-muted-foreground", className)}>
      {shared
        ? formatMessage(
          { id: "composer.versions.part_one_shared", defaultMessage: "{networks}: only part 1 goes out there." },
          { networks: formatList(names, { type: "conjunction" }) },
        )
        : formatMessage(
          { id: "composer.versions.part_one_tab", defaultMessage: "{network} takes no multi-part posts: only part 1 goes out here." },
          { network: names[0] },
        )}
    </p>
  )
}
