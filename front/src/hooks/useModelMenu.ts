"use client"

import { useCallback, useContext, useMemo } from "react"
import { ReferenceDataContext } from "@/contexts/ReferenceDataContext"
import { subscriptionProviderOf } from "@/lib/localAi"
import type { AIModelItem, AllReferences, LocalAiTransport, ModelSection, ModelSectionState } from "@/types/reference"

/**
 * A model menu's groups while Postory runs locally on a subscription (Claude, Codex, …):
 * the API models as every menu lists them, then one section per subscription. With no
 * sections (production, or local with the mode off) a menu is exactly its own list.
 */

type MenuRefs = Pick<AllReferences, "aiModels" | "modelSections"> | null | undefined

/**
 * Whether a model is a local subscription's: a section's row in the live catalogue, else by its stable id
 * (`<provider>-subscription[-…]`), so a stored choice stays recognizable when the optional local catalogue is absent.
 */
export function isSubscriptionModel(slug: string | null | undefined, refs?: MenuRefs): boolean {
  if (!slug) return false
  if (refs?.aiModels.some((m) => m.slug === slug && !!m.section)) return true
  return subscriptionProviderOf(slug) !== null
}

/** One subscription section of a model menu, ready to render. */
export interface ModelMenuSection {
  key: string
  /** "Claude subscription". */
  title: string
  state: ModelSectionState
  ready: boolean
  /** Why it is not ready ("Not logged in."); null when ready. */
  message: string | null
  /** When the spent limit resets (ISO 8601 UTC), while limited. */
  resetsAt: string | null
  /** The section's model rows, in the catalogue's order (a subscription has one per writer). */
  models: AIModelItem[]
  /** Whether its models can be newly picked: the section is ready (each enabled one, `isSectionModelPickable`). */
  pickable: boolean
  /** How its models are reached: a subscription's CLI (`bridge`, the default) or an Ollama server. */
  transport: LocalAiTransport
}

/** Every bridge provider shares one local service, so its start command is shown once. */
export function startCommandShownBefore(sections: readonly ModelMenuSection[], index: number): boolean {
  const down = (s: ModelMenuSection | undefined) => s?.state === "unavailable" && s.transport === "bridge"
  return down(sections[index]) && sections.slice(0, index).some(down)
}

export interface ModelMenuGroups<T> {
  /** The menu's own models less the sections' ones, in the menu's order. */
  models: T[]
  /** Empty when there are no sections: the menu renders `models` as it always has. */
  sections: ModelMenuSection[]
}

/** Shared text, image and source-menu section state, including a held unavailable choice. */
export function modelMenuSection(section: ModelSection | undefined, key: string, models: AIModelItem[] = []): ModelMenuSection {
  const state = section?.state ?? "unavailable"
  return {
    key, title: section?.title ?? `${key.charAt(0).toUpperCase()}${key.slice(1)} subscription`,
    state, ready: state === "ready", pickable: state === "ready", models,
    message: section?.message ?? null, resetsAt: section?.resetsAt ?? null,
    transport: section?.transport ?? "bridge",
  }
}

/** The label of a selected subscription model, for a menu's trigger. */
export interface SubscriptionModelLabel {
  slug: string
  /** The model's name where no header says the subscription ("Claude Sonnet 5.6 (subscription)"). */
  name: string
  /** Its name under the section's header ("Claude Sonnet 5.6"). */
  menuName: string
  sectionKey: string
  /** "Claude subscription". */
  sectionTitle: string
  state: ModelSectionState
  ready: boolean
}

function sectionModel(refs: MenuRefs, slug: string | null | undefined): AIModelItem | null {
  if (!slug || !refs?.modelSections?.length) return null
  return refs.aiModels.find((m) => m.slug === slug && !!m.section) ?? null
}

/**
 * Splits a menu's models into the API ones and the subscription sections. `models` is the
 * list the menu shows today (most filter it by `isPickableModel`); a section takes its
 * model from the catalogue, so a section whose model cannot be picked now still shows.
 */
export function modelMenuGroups<T extends { slug: string }>(models: readonly T[], refs: MenuRefs): ModelMenuGroups<T> {
  const sections = refs?.modelSections ?? []
  if (sections.length === 0) return { models: [...models], sections: [] }
  const sectionSlugs = new Set(refs!.aiModels.filter((m) => !!m.section).map((m) => m.slug))
  return {
    models: models.filter((m) => !sectionSlugs.has(m.slug)),
    sections: sections.map((s) => modelMenuSection(s, s.key, refs!.aiModels.filter((m) => m.section === s.key))),
  }
}

/** Whether a section's model can be newly picked: its section is ready and the model enabled. */
export function isSectionModelPickable(section: Pick<ModelMenuSection, "pickable">, model: Pick<AIModelItem, "isDisabled">): boolean {
  return section.pickable && !model.isDisabled
}

/** The selected model's subscription label, or null for an API model (and with no sections). */
export function subscriptionModelLabel(slug: string | null | undefined, refs: MenuRefs): SubscriptionModelLabel | null {
  const model = sectionModel(refs, slug)
  const section = model && refs?.modelSections?.find((s) => s.key === model.section)
  if (!model || !section) return null
  return {
    slug: model.slug,
    name: model.name,
    menuName: model.menuName ?? model.name,
    sectionKey: section.key,
    sectionTitle: section.title,
    state: section.state,
    ready: section.state === "ready",
  }
}

/**
 * Whether `slug` is a subscription model whose section is not ready: it cannot be newly
 * picked, though a chat or a stored pick holding it keeps it.
 */
export function isUnreadySubscriptionModel(slug: string | null | undefined, refs: MenuRefs): boolean {
  const model = sectionModel(refs, slug)
  return !!model && model.sectionReady !== true
}

/**
 * A model menu's groups over the live catalogue, `onOpenChange` for the menu (on open it
 * re-reads the subscriptions' state quietly, only while there are sections) and the
 * label of a selected subscription model. Works outside a ReferenceDataProvider too:
 * no sections then.
 */
export function useModelMenu<T extends { slug: string }>(models: readonly T[]) {
  const refs = useContext(ReferenceDataContext)
  const data = refs?.data
  const reloadQuietly = refs?.reloadQuietly
  const groups = useMemo(() => modelMenuGroups(models, data), [models, data])
  const hasSections = groups.sections.length > 0
  const onOpenChange = useCallback((open: boolean) => {
    if (open && hasSections) void reloadQuietly?.()
  }, [hasSections, reloadQuietly])
  const labelFor = useCallback((slug: string | null | undefined) => subscriptionModelLabel(slug, data), [data])
  return { ...groups, onOpenChange, labelFor }
}
