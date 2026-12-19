"use client"

import { useCallback, useContext, useEffect, useMemo } from "react"

import { ReferenceDataContext, ReferenceDataLoadContext } from "@/contexts/ReferenceDataContext"
import { modelMenuSection, type ModelMenuSection } from "@/hooks/useModelMenu"
import { usePlanStatus } from "@/hooks/usePlanStatus"
import { subscriptionProviderOf } from "@/lib/localAi"
import type { AiImageModel, AiImageModels } from "@/services/aiImages"

/**
 * Whether an image model is drawn on a local subscription: the server lists such models only while
 * Postory runs locally with the mode on, never in production, each with its provider in `subscription`. A model
 * given by id alone (a made picture, a stored pick) is known by its id, `<provider>-subscription-image`.
 */
export function isSubscriptionImageModel(id: string | null | undefined): boolean {
  return subscriptionProviderOf(id) !== null
}

/** A media model (an image's or a video's) a subscription may make: its id and its provider, null for an API model. */
type MediaModel = { id: string; subscription?: string | null }

/** The provider that draws a model: its `subscription` field, else the one its id names; null for an API model. */
export function imageModelProvider(model: MediaModel): string | null {
  return model.subscription || subscriptionProviderOf(model.id)
}

/** Whether a menu of these models stands in two columns: the API models, and the subscriptions' to their right. */
export function hasModelColumns(models: readonly MediaModel[] | null | undefined): boolean {
  return !!models?.some(imageModelProvider) && models.some((m) => !imageModelProvider(m))
}

/** One subscription's model in a menu: its section (state, login command) and the model. */
export interface ImageModelSection<T extends MediaModel = AiImageModel> {
  section: ModelMenuSection
  model: T
}

/**
 * An unselected image always uses an API model, even with an older local catalogue. `within`: the most an image
 * may cost (the free trial's): a default that costs more once it has a photo gives way to the first model that
 * fits, so the trial's images are never refused at the default.
 */
export function apiImageDefault(models: AiImageModels | null | undefined, within: number | null = null): string | null {
  const available = models?.models.filter((model) => !imageModelProvider(model)) ?? []
  const usual = available.find((model) => model.id === models?.default_model) ?? available[0] ?? null
  if (within === null || !usual) return usual?.id ?? null
  const fits = (model: AiImageModel) => model.price_credits_with_photos <= within
  return (fits(usual) ? usual : available.find(fits) ?? usual).id
}

/** {@link apiImageDefault} for this account: on the free trial, a model its images may use. */
export function useImageDefault(models: AiImageModels | null | undefined): string | null {
  // Read only once there are models: an unverified email is refused both.
  const { status } = usePlanStatus({ enabled: !!models })
  return apiImageDefault(models, status?.trial.limited ? status.trial.image_max_credits : null)
}

/**
 * The image and video menus' groups: the API models as every menu lists them, then one section per subscription model, its
 * state from the text menus' sections. With no subscription model (production, the mode off) `models` is the list
 * as it always was and `sections` is empty. `onOpen` re-reads the states quietly, only while there are sections.
 */
export function useImageModelSections<T extends MediaModel = AiImageModel>(models: readonly T[] | null | undefined) {
  const refs = useContext(ReferenceDataContext)
  const data = refs?.data
  const reloadQuietly = refs?.reloadQuietly
  const ensureLoaded = useContext(ReferenceDataLoadContext)
  const groups = useMemo(() => {
    const all = models ?? []
    const sections: ImageModelSection<T>[] = all.flatMap((m) => {
      const key = imageModelProvider(m)
      return key ? [{ section: modelMenuSection(data?.modelSections?.find((s) => s.key === key), key), model: m }] : []
    })
    return { models: all.filter((m) => !imageModelProvider(m)), sections }
  }, [models, data])
  const hasSections = groups.sections.length > 0
  // A page that opens a media menu first (Media, opened directly) has not read the catalogue yet: without it every
  // subscription section reads "Local AI isn't running" while the bridge is ready (S1 qa).
  useEffect(() => {
    if (hasSections) ensureLoaded()
  }, [hasSections, ensureLoaded])
  const onOpen = useCallback(() => {
    if (hasSections) void reloadQuietly?.()
  }, [hasSections, reloadQuietly])
  /** The picked model's section while it is a subscription's, else null. */
  const sectionOf = useCallback(
    (id: string | null | undefined) => groups.sections.find((s) => s.model.id === id)?.section ?? null,
    [groups.sections],
  )
  /** A provider's section from the text menus' states, for a held choice the models no longer list; null while
   * the provider has none (it is off). */
  const providerSection = useCallback((key: string): ModelMenuSection | null => {
    const found = data?.modelSections?.find((s) => s.key === key)
    return found ? modelMenuSection(found, key) : null
  }, [data])
  /** Whether the subscriptions' states have been read: before that a missing section is unknown, never "Local AI
   * isn't running" (a cold Media open flashed it for ~2.7 s while the bridge was ready). */
  const statesKnown = data != null
  return { ...groups, onOpen, sectionOf, providerSection, statesKnown }
}
