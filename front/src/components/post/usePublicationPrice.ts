"use client"

import { useEffect, useState } from "react"
import type { PublicationPrice } from "@/lib/publicationCost"
import { getUsage } from "@/services/usage"

/** The usage snapshot a publish confirm waits for: missing or failed, the confirm stays closed. */
export function usePublicationPrice(enabled: boolean) {
  const [price, setPrice] = useState<PublicationPrice | null>(null)
  const [failed, setFailed] = useState(false)
  const [revision, retry] = useState(0)
  useEffect(() => {
    if (!enabled) return
    let live = true
    getUsage().then(({ metrics }) => {
      if (!live) return
      const base = metrics.publish_credit_cost
      const surcharge = metrics.x_root_link_surcharge
      if (typeof base !== "number" || !Number.isFinite(base) || base < 0
        || typeof surcharge !== "number" || !Number.isFinite(surcharge) || surcharge < 0) {
        setPrice(null)
        setFailed(true)
        return
      }
      setPrice({ base, surcharge, xPostsLeft: metrics.x_posts_left ?? null, xOverage: metrics.x_overage ?? 0 })
      setFailed(false)
    }).catch(() => {
      if (live) { setPrice(null); setFailed(true) }
    })
    return () => { live = false }
  }, [enabled, revision])
  return { price, failed, retry: () => { setFailed(false); setPrice(null); retry((value) => value + 1) } }
}
