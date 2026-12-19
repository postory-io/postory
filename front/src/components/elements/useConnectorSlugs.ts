"use client"

import { useEffect, useState } from "react"

import { listToolConnections, listToolConnectorCatalog } from "@/services/toolConnectors"

const NONE: ReadonlySet<string> = new Set()

/**
 * The `@slug`s connectors hold — every catalog connector's and each of the user's connections' — which
 * no element may take (one `@` namespace): the form shows the slug the server will save
 * (`notion` → `notion-2`) before it does. Not read, the server still refuses; the form says it then.
 */
export function useConnectorSlugs(enabled: boolean): ReadonlySet<string> {
  const [slugs, setSlugs] = useState<ReadonlySet<string>>(NONE)
  useEffect(() => {
    if (!enabled) return
    let live = true
    Promise.all([listToolConnectorCatalog(), listToolConnections()])
      .then(([catalog, mine]) => {
        if (!live) return
        setSlugs(new Set([
          ...catalog.map((entry) => entry.slug.toLowerCase()),
          ...mine.connections.map((connection) => connection.chat_slug.toLowerCase()),
        ]))
      })
      // Unread (a plan without connectors, offline): nothing to step past here; the server still refuses a taken one.
      .catch(() => undefined)
    return () => { live = false }
  }, [enabled])
  return enabled ? slugs : NONE
}

/** `base`, else `base-2`, `base-3`… — the first not taken (back/app/services/slugs.py `free_slug`). */
export function freeSlug(base: string, taken: (slug: string) => boolean, max = 64): string {
  if (!base) return base
  let slug = base
  for (let n = 2; taken(slug); n += 1) {
    const suffix = `-${n}`
    slug = `${base.slice(0, max - suffix.length).replace(/-+$/, "")}${suffix}`
  }
  return slug
}
