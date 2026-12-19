import { useEffect, useRef, useState } from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { MAX_MEDIA_PER_POST } from "@/hooks/useMediaUpload"
import { mediaMaxPerPart } from "@/lib/networkLimits"
import { apiErrorText, refusalDetail } from "@/lib/apiErrorText"
import { reportClientError } from "@/lib/reportClientError"
import { isLimitError, isXReauthError } from "@/services/api"
import { attachFromLibrary, type AttachedMedia, type MediaAsset } from "@/services/mediaLibrary"
import { settingsValues } from "@/components/post/ComposerNetworkSettings"
import { libraryPickCap, libraryPickRefusal } from "@/components/post/libraryPickRules"
import type { ComposerAssistantStateStage } from "@/components/post/composerContext"

interface SeedDeps {
  ensureDraftPost: () => Promise<string>
  appendLibraryMedia: (attached: AttachedMedia[]) => void
}

/** Up to three names, then "+N". */
function nameList(assets: MediaAsset[]): string {
  const shown = assets.slice(0, 3).map((asset) => asset.file_name).join(", ")
  return assets.length > 3 ? `${shown} +${assets.length - 3}` : shown
}

/**
 * A new composer opened with library files (the Media page's Create post):
 * once per open, after the opening account is ticked, the files go onto the
 * draft the same way the composer's From library picker puts them there —
 * the draft made at attach time, each file copied by `attachFromLibrary`, in
 * order, under the picker's rules for the ticked networks (one video, X and
 * Bluesky's mixes and caps). A file the post has no room for, or that its
 * networks refuse, is named in a toast; nothing is dropped silently.
 */
export function useComposerLibrarySeed(ctx: ComposerAssistantStateStage, { ensureDraftPost, appendLibraryMedia }: SeedDeps) {
  const intl = useIntl()
  const {
    open, initialLibraryAssets, isEditMode, connectors, selectedPublishAccounts, selectedScheduleAccounts,
    settingsForConnection, setIsPreparingMediaDraft,
  } = ctx
  // Armed once the accounts are known, from a microtask: the seed runs in the
  // render that also carries the lifecycle's opening tick (an effect of the same commit).
  const [armed, setArmed] = useState(false)
  const doneRef = useRef(false)
  // Open and mounted: a close drops the files still on their way (its draft is deleted).
  const liveRef = useRef(false)
  useEffect(() => {
    liveRef.current = open
    return () => { liveRef.current = false }
  }, [open])
  useEffect(() => {
    if (!open) {
      doneRef.current = false
      queueMicrotask(() => setArmed(false))
      return
    }
    if (!doneRef.current && !isEditMode && initialLibraryAssets?.length && connectors.length > 0) queueMicrotask(() => setArmed(true))
  }, [open, isEditMode, initialLibraryAssets, connectors.length])

  useEffect(() => {
    if (!armed || doneRef.current || !initialLibraryAssets?.length) return
    doneRef.current = true
    const ticked = new Set([...selectedPublishAccounts, ...selectedScheduleAccounts])
    const destinations = connectors.filter((connector) => ticked.has(connector.id))
    const platforms = destinations
    const postTypeIds = destinations.map((connector) => settingsValues(settingsForConnection(connector.id)).post_type)
    // The toolbar's own number: the ticked networks' limit, never past the uploader's.
    const maxMedia = Math.min(mediaMaxPerPart(platforms, postTypeIds), MAX_MEDIA_PER_POST)

    const picked: MediaAsset[] = []
    const noRoom: MediaAsset[] = []
    for (const asset of initialLibraryAssets) {
      const rule = libraryPickRefusal(intl, [], picked, asset, platforms)
      if (rule) {
        toast.error(intl.formatMessage(
          { id: "composer.media.library_seed_refused", defaultMessage: "{name} wasn't added: {reason}" },
          { name: asset.file_name, reason: rule },
        ))
        continue
      }
      if (picked.length + 1 > libraryPickCap(maxMedia, [], platforms, [...picked, asset])) {
        noRoom.push(asset)
        continue
      }
      picked.push(asset)
    }
    if (noRoom.length) {
      toast.info(
        intl.formatMessage(
          { id: "composer.media.library_seed_no_room", defaultMessage: "{count, plural, one {# file wasn't added} other {# files weren't added}}: this post takes up to {max}." },
          { count: noRoom.length, max: Math.max(1, libraryPickCap(maxMedia, [], platforms, picked)) },
        ),
        { description: nameList(noRoom) },
      )
    }
    if (picked.length === 0) return

    void (async () => {
      let postId: string
      try {
        postId = await ensureDraftPost()
      } catch (err) {
        reportClientError("create draft for library seed", err)
        if (liveRef.current && !isLimitError(err) && !isXReauthError(err)) {
          toast.error(intl.formatMessage({ id: "composer.media.attach_failed", defaultMessage: "Couldn't attach media — please try again" }), {
            description: refusalDetail(err, intl),
          })
        }
        return
      }
      if (!liveRef.current) return
      // The files are on their way: the composer waits for them as for an upload.
      setIsPreparingMediaDraft(true)
      const attached: AttachedMedia[] = []
      try {
        for (const asset of picked) {
          attached.push(await attachFromLibrary(postId, asset.id))
          if (!liveRef.current) return
        }
      } catch (err) {
        // Closed meanwhile: its draft is deleted, so the rest has nowhere to go.
        if (!liveRef.current) return
        toast.error(intl.formatMessage({ id: "media_library.attach_failed", defaultMessage: "Couldn't add that file" }), {
          description: apiErrorText(err, intl),
        })
        reportClientError("attach library seed", err)
      } finally {
        if (liveRef.current) setIsPreparingMediaDraft(false)
      }
      if (liveRef.current) appendLibraryMedia(attached)
    })()
    // Once per open, on arming: the accounts and settings read are those of that render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [armed])
}
