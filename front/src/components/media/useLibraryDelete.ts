"use client"

import { useCallback, useState } from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { apiErrorText } from "@/lib/apiErrorText"
import { deleteMediaAssets, type MediaAsset } from "@/services/mediaLibrary"

/** The question on screen: confirm the delete, or (posts, elements or skills hold some) confirm those again. */
export interface DeleteAsk {
  assets: MediaAsset[]
  stage: "confirm" | "in_use"
  /** Posts holding each in-use file, by id, as the server counted them. */
  posts: Record<string, number>
  /** `in_use`: what else holds them, as the server answered. */
  inElements?: boolean
  inSkills?: boolean
}

interface Options {
  /** Drop the deleted files from the list. */
  onDeleted: (assets: MediaAsset[]) => void
}

/**
 * Deleting library files, one or many, always after a confirm. A file the
 * user did not know is in posts (the list's count was stale) comes back from
 * the server and is asked about again; a file storage could not delete stays
 * in the library, marked, with a "Try again" that needs no new confirm unless
 * posts, elements or skills hold the file by then.
 */
export function useLibraryDelete({ onDeleted }: Options) {
  const intl = useIntl()
  const [ask, setAsk] = useState<DeleteAsk | null>(null)
  const [busy, setBusy] = useState<Set<string>>(() => new Set())
  const [failed, setFailed] = useState<Set<string>>(() => new Set())

  const run = useCallback(async (assets: MediaAsset[], force: boolean) => {
    const ids = assets.map((asset) => asset.id)
    setBusy((prev) => new Set([...prev, ...ids]))
    try {
      const result = await deleteMediaAssets(ids, force)
      // A file already gone is as good as deleted: its stale tile goes too.
      const deleted = new Set([...result.deleted, ...result.not_found])
      onDeleted(assets.filter((asset) => deleted.has(asset.id)))
      setFailed((prev) => new Set([...prev, ...result.failed].filter((id) => !deleted.has(id))))
      if (result.failed.length) {
        toast.error(
          intl.formatMessage(
            { id: "media_library.delete_failed_count", defaultMessage: "{count, plural, one {# file wasn't deleted} other {# files weren't deleted}}" },
            { count: result.failed.length },
          ),
          { description: intl.formatMessage({ id: "media_library.delete_failed_hint", defaultMessage: "They are still in your library. Try again." }) },
        )
      }
      const inUse = assets.filter((asset) => result.in_use.some((entry) => entry.id === asset.id))
      setAsk(inUse.length
        ? {
            assets: inUse,
            stage: "in_use",
            posts: Object.fromEntries(result.in_use.map((entry) => [entry.id, entry.post_ids.length])),
            inElements: result.in_use.some((entry) => !!entry.elements?.length),
            inSkills: result.in_use.some((entry) => !!entry.skills?.length),
          }
        : null)
    } catch (err) {
      setFailed((prev) => new Set([...prev, ...ids]))
      setAsk(null)
      toast.error(intl.formatMessage({ id: "media_library.delete_failed", defaultMessage: "Couldn't delete that file" }), {
        description: apiErrorText(err, intl),
      })
      throw err
    } finally {
      setBusy((prev) => new Set([...prev].filter((id) => !ids.includes(id))))
    }
  }, [intl, onDeleted])

  /** Ask before deleting these files. */
  const request = useCallback((assets: MediaAsset[]) => {
    if (assets.length) setAsk({ assets, stage: "confirm", posts: {} })
  }, [])

  /** The user said yes: files they were told are in posts, their elements or a skill (`held`) go too. */
  const confirm = useCallback((held = false) => {
    if (!ask) return Promise.resolve()
    const force = ask.stage === "in_use" || held || ask.assets.some((asset) => asset.used_in_posts > 0)
    return run(ask.assets, force)
  }, [ask, run])

  /** A file storage did not delete: the user already confirmed it, so it goes unless it is in use now (asked again). */
  const retry = useCallback((asset: MediaAsset) => run([asset], false), [run])

  return {
    ask,
    cancel: () => setAsk(null),
    request,
    confirm,
    retry,
    busy,
    failed,
  }
}
