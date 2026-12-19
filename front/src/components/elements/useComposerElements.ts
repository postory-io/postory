"use client"

import { useCallback, useMemo } from "react"

import { typedSlugs } from "@/components/skills/skillText"
import { useElements } from "@/hooks/useElements"
import type { Element } from "@/types/elements"

import { addElementSlug, removeElementSlug, typedElements } from "./elementTokens"

/** The `/slug`s the items' texts hold: the server applies those skills with the text that names the items. */
const skillSlugsOf = (items: Element[]) => new Set(items.flatMap((item) => [...typedSlugs(item.text)]))

/**
 * A text's elements: the user's items for its `@` menu and panel, and the
 * ones the text being written names. Off (a composer with no agent run) loads nothing.
 */
export function useComposerElements(
  enabled: boolean,
  { message, setMessage }: { message: string; setMessage: (message: string) => void },
) {
  const { items, isLoading, loaded, failed, refresh, markUsed } = useElements({ enabled })
  const chosen = useMemo(() => typedElements(message, items), [message, items])
  const chosenIds = useMemo(() => chosen.map((item) => item.id), [chosen])
  /** Every item's slug: the text draws its `@slug` in colour. */
  const slugs = useMemo(() => new Set(items.map((item) => item.slug)), [items])
  const skillSlugs = useMemo(() => skillSlugsOf(chosen), [chosen])
  /** A panel tile: on adds `@slug ` to the text, off takes it out. */
  const toggle = useCallback((item: Element) => {
    setMessage(chosenIds.includes(item.id) ? removeElementSlug(message, item.slug) : addElementSlug(message, item.slug))
  }, [chosenIds, message, setMessage])
  return { items, isLoading, loaded, failed, refresh, markUsed, chosen, chosenIds, slugs, skillSlugs, toggle }
}
