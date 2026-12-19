"use client"

import { useIntl } from "react-intl"
import { useClientNow } from "@/hooks/useClientNow"
import { nextPartLabel } from "@/lib/nextPart"

/** "next part in 5 min", counting down: when a thread waiting between parts sends its next one. */
export function NextPartWhen({ at }: { at: string }) {
  const intl = useIntl()
  const now = useClientNow(10_000)
  return now ? <span data-testid="next-part-when">{nextPartLabel(at, now, intl)}</span> : null
}
