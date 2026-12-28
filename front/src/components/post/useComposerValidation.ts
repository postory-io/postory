import { useEffect, useCallback, useMemo, useState } from "react"
import { useIntl } from "react-intl"
import {
  isScheduleWrite,
  isSentDelivery,
  scheduleToIso,
} from "@/components/post/composerScheduleDiff"
import {
  commentMediaError,
  imageTypeError,
  mediaRequiredError,
  mediaRulesError,
  threadsVideoSpecError,
  tiktokVideoSpecError,
  type AttachmentKinds,
} from "@/components/post/postMediaCompatibility"
import { postCharLimit } from "@/types/post"
import { useNetworks } from "@/contexts/NetworksContext"
import type { PartInput, PostMedia } from "@/types/post"
import type { ConnectorResponse } from "@/types/connector"
import { accountCharHardLimit } from "@/components/post/sessionPostLimits"
import { blankRootAllowed, blankRootCopyIds, firstPartIssue, deliveryPermissionIssue, multipartTextError, multipartTextIssue } from "@/components/post/composerTextIssue"
import { blueskyVideoLimit, oversizedVideo } from "@/lib/mediaTypes"
import { durationLabel, wholeMb } from "@/lib/mediaLimitLabels"
import { countHashtags, hashtagLimit, mediaRules, postTypeFor, settingsSchema } from "@/lib/networkLimits"
import { networkName, accountCapabilityState, networkOffers, takesCapability } from "@/lib/capabilities"
import { settingsValues } from "@/components/post/ComposerNetworkSettings"
import { settingIssue } from "@/components/post/networkSettingsSchema"
import { tiktokAccountIssue, useTikTokCreators } from "@/components/post/tiktokAccount"
import { postTypeIssue, postTypeLabel } from "@/components/post/postTypeIssues"
import { useMediaSizes } from "@/components/post/useMediaSizes"
import { liveMedia } from "@/hooks/media/mediaUploadItems"
import { sharedTextTargets } from "@/lib/accountParts"
import type { ComposerAssistantScopeStage } from "@/components/post/composerContext"

/** What a network asks before it takes the post, and where it is answered: the media, the channel's settings or a part. */
interface RequirementIssue {
  message: string
  code?: "network_media" | "network_setting"
  part?: number
}

export { multipartTextError } from "@/components/post/composerTextIssue"

/** What the audio rule reads of an attached audio file. */
const audioFact = (item: PostMedia) => ({ mimeType: item.mimeType, fileSize: item.fileSize })

export function useComposerValidation(ctx: ComposerAssistantScopeStage) {
  const {
    connectors, newPostConnectionId, isThread, threadMedia, selectedPublishAccounts,
    contentOverrides, partsOverrides, activeCopyTarget, settingsForConnection, lastPending,
    selectedScheduleAccounts, schedules, existingRows, scheduleModeForAccount, newPostMedia,
    newPostUploads, postConnectionIds, variantConnectionIds, canonicalParts, effectivePartsFor, firstComment, commentOverrides,
    initialPost, publishPrefs, ensurePublishPrefs, open,
  } = ctx
  const intl = useIntl()
  const networks = useNetworks()

  // The minute a planned time is judged against moves on while the composer is
  // open: a When that passes turns Schedule off and says why, without waiting
  // for an edit to re-render it.
  const [minute, setMinute] = useState(() => Math.floor(Date.now() / 60_000))
  const watchingTime = !!open && selectedScheduleAccounts.size > 0
  useEffect(() => {
    if (!watchingTime) return
    const tick = () => setMinute(Math.floor(Date.now() / 60_000))
    tick()
    const timer = window.setInterval(tick, 10_000)
    return () => window.clearInterval(timer)
  }, [watchingTime])

  // Accounts this post will actually go to: the selected schedule accounts when
  // scheduling, otherwise the single composer account. Drives the char counter.
  const targetConnectors = useMemo<(ConnectorResponse | undefined)[]>(() => {
    const byId = (id: string | null | undefined) => connectors.find((c) => c.id === id)
    if (activeCopyTarget !== "shared") return [byId(activeCopyTarget)]
    const inheritedTargetIds = sharedTextTargets(variantConnectionIds, contentOverrides, partsOverrides)
    if (inheritedTargetIds.length > 0) return inheritedTargetIds.map(byId)
    if (variantConnectionIds.size > 0) return Array.from(variantConnectionIds).map(byId)
    return [byId(newPostConnectionId)]
  }, [activeCopyTarget, variantConnectionIds, contentOverrides, partsOverrides, connectors, newPostConnectionId])
  // Every ticked channel has its own version: the shared text goes nowhere, so no
  // network's limit applies to it (Bluesky's 300 stayed red after Adapt
  // gave Bluesky its own 285-character copy).
  const sharedTextUnused = activeCopyTarget === "shared" && variantConnectionIds.size > 0 &&
    sharedTextTargets(variantConnectionIds, contentOverrides, partsOverrides).length === 0
  const targetPlatforms = useMemo<(string | null | undefined)[]>(
    () => targetConnectors.map((connector) => connector?.platform),
    [targetConnectors],
  )

  // Bluesky rejects videos over its cap (the catalog's) at publish time. This
  // blocks the Bluesky accounts specifically rather than the whole submit — the
  // same video still goes out to X/Threads — and reads in-flight uploads too,
  // which the catalog check below sees only once they land.
  // Only what will send counts: an expired attachment (status "removed") and a
  // failed upload tile go nowhere, as the counters.
  const liveThreadMedia = useMemo(() => liveMedia(threadMedia), [threadMedia])
  const liveNewPostMedia = useMemo(() => liveMedia(newPostMedia), [newPostMedia])
  const liveUploads = useMemo(() => newPostUploads.filter((u) => u.status !== "error"), [newPostUploads])
  const attachedVideoSizes = useMemo(() => {
    const media = isThread ? liveThreadMedia : liveNewPostMedia
    return [
      ...media.filter((m) => m.mediaType === "video").map((m) => m.fileSize),
      ...liveUploads.filter((u) => u.isVideo).map((u) => u.file.size),
    ]
  }, [isThread, liveThreadMedia, liveNewPostMedia, liveUploads])

  const attachmentKinds = useMemo(() => {
    const uploaded = isThread ? liveThreadMedia : liveNewPostMedia
    const uploadedImages = uploaded.filter((item) => item.mediaType === "image")
    const pendingImages = liveUploads.filter((item) => !item.isVideo && !item.isAudio)
    return {
      images:
        uploadedImages.length + pendingImages.length,
      videos:
        uploaded.filter((item) => item.mediaType === "video").length +
        liveUploads.filter((item) => item.isVideo).length,
      gifs:
        uploadedImages.filter((item) => item.mimeType === "image/gif").length +
        pendingImages.filter((item) => item.file.type === "image/gif").length,
      audios: [
        ...uploaded.filter((item) => item.mediaType === "audio").map(audioFact),
        ...liveUploads.filter((item) => item.isAudio).map((item) => ({ mimeType: item.file.type, fileSize: item.file.size })),
      ],
    }
  }, [isThread, liveThreadMedia, liveNewPostMedia, liveUploads])

  // Each part's attachment kinds, from the parts an account will actually send
  // (`effectivePartsFor`): read where they are validated, never from
  // `threadPartsRef` during render (`react-hooks/refs`): a memo over the ref
  // recomputed only when `threadMedia` changed, and checked an account's own
  // parts against the shared ones.
  const threadMediaById = useMemo(() => new Map(liveThreadMedia.map((item) => [item.id, item])), [liveThreadMedia])
  const partAttachmentKinds = useCallback((parts: PartInput[]) => parts.map((part) => {
    const partMedia = part.mediaIds
      .map((id) => threadMediaById.get(id))
      .filter((item): item is PostMedia => !!item)
    const images = partMedia.filter((item) => item.mediaType === "image")
    return {
      images: images.length,
      videos: partMedia.filter((item) => item.mediaType === "video").length,
      gifs: images.filter((item) => item.mimeType === "image/gif").length,
      audios: partMedia.filter((item) => item.mediaType === "audio").map(audioFact),
    }
  }), [threadMediaById])

  // Threads refuses a video over 5 minutes. Its length comes
  // from the backend's read of the uploaded file, so an upload still in flight
  // is checked once it lands.
  const threadsVideoError = useMemo(
    () => threadsVideoSpecError(intl, isThread ? liveThreadMedia : liveNewPostMedia),
    // The duration is the network catalog's: recompute when it arrives.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [intl, isThread, liveThreadMedia, liveNewPostMedia, networks],
  )

  // TikTok refuses a video outside 23-60 fps or 360-4096 px a side, but only
  // at publish: named on the TikTok target before it goes.
  const tiktokVideoError = useMemo(
    () => tiktokVideoSpecError(intl, isThread ? liveThreadMedia : liveNewPostMedia),
    [intl, isThread, liveThreadMedia, liveNewPostMedia],
  )

  // The image types an account's parts send: a network takes only those its
  // catalog entry lists (`image_mimes`: no GIF on Instagram, no WebP on
  // LinkedIn). A thread's are its own parts' only, as the send checks them
  // (`publish_media_preflight`): a GIF in part 2 never blocks an Instagram
  // that sends part 1 alone. A one-part post sends
  // every attachment, uploads still in flight too.
  const plainImageMimes = useMemo(() => [
    ...liveNewPostMedia.filter((item) => item.mediaType === "image").map((item) => item.mimeType),
    ...liveUploads.filter((item) => !item.isVideo && !item.isAudio).map((item) => item.file.type),
  ], [liveNewPostMedia, liveUploads])
  const partsImageMimes = useCallback((parts: PartInput[]): string[] => (isThread
    ? parts.flatMap((part) => part.mediaIds.map((id) => threadMediaById.get(id)))
      .filter((item): item is PostMedia => item?.mediaType === "image")
      .map((item) => item.mimeType)
    : plainImageMimes), [isThread, threadMediaById, plainImageMimes])

  const blueskyVideoMax = blueskyVideoLimit()
  const oversizedBlueskyVideo = useMemo(
    () => oversizedVideo(attachedVideoSizes, blueskyVideoMax),
    [attachedVideoSizes, blueskyVideoMax],
  )

  // Bluesky accounts the user has actually targeted with that oversized video.
  const blockedBlueskyIds = useMemo<Set<string>>(() => {
    if (oversizedBlueskyVideo === null) return new Set()
    const ids = variantConnectionIds.size > 0
      ? Array.from(variantConnectionIds)
      : newPostConnectionId
        ? [newPostConnectionId]
        : []
    return new Set(
      ids.filter((id) => connectors.find((c) => c.id === id)?.platform === "bluesky"),
    )
  }, [
    oversizedBlueskyVideo,
    variantConnectionIds,
    newPostConnectionId,
    connectors,
  ])

  const hasBlueskyVideoBlock = blockedBlueskyIds.size > 0

  // Strictest soft target (counter turns amber past this) and hard ceiling
  // (blocks submission past this — the account's own publish limit, as the
  // publisher checks it: 280 for an X account X told us is free, else 25000).
  // Each account's own written-for limit (`text_limits.limit`), as the
  // per-account counters read it — not its platform's base.
  const charSoftLimit = useMemo(
    () => Math.min(...targetConnectors.map((connector) =>
      connector ? accountCharHardLimit(connector) : postCharLimit(null))),
    // The limits are the network registry's: recompute when it arrives.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [targetConnectors, networks],
  )
  // Only surface a platform char limit once a concrete platform is targeted —
  // with "No account" there's no real limit, so we show just the running count
  // (no "/ 280"). The 280 cap is X-specific; Threads is 500, LinkedIn 3000.
  const hasTargetPlatform = useMemo(
    () => targetPlatforms.some((p) => !!p),
    [targetPlatforms],
  )
  // An Instagram or Facebook post with uploaded media on part 1 may have no
  // caption (a photo-only post, a story), as the server judges it
  // (`publish_media_meta.blank_root_allowed`); an answer to a comment, later
  // parts, text-only posts and other networks still need words.
  const isReply = !!initialPost?.replyTo
  const blankRootOk = useCallback((platform: string | null | undefined, parts: PartInput[]): boolean => {
    const media = isThread ? threadMediaById : new Map(newPostMedia.map((item) => [item.id, item]))
    const partOneHasMedia = (parts[0]?.mediaIds ?? []).some((id) => media.get(id)?.status === "uploaded")
    return blankRootAllowed(platform, partOneHasMedia, isReply)
  }, [isThread, threadMediaById, newPostMedia, isReply])
  // Most accounts need no finisher grant check. Read preferences for every
  // selected account whose finisher might actually require reconnecting.
  useEffect(() => {
    for (const account of connectors) {
      const selected = variantConnectionIds.has(account.id) || account.id === newPostConnectionId
      if (selected && networkOffers(account.platform, "finisher") && accountCapabilityState(account, "finisher") !== "available") {
        ensurePublishPrefs(account.id)
      }
    }
  }, [connectors, variantConnectionIds, newPostConnectionId, ensurePublishPrefs, networks])

  const permissionFor = useCallback((account: ConnectorResponse, partCount: number) =>
    deliveryPermissionIssue(intl, account, partCount, {
      isGhost: !!settingsForConnection(account.id).isGhost, isReply,
      prefs: publishPrefs?.[account.id], firstComment, firstCommentDelaySeconds: null,
      commentOverride: commentOverrides[account.id],
    }), [intl, settingsForConnection, isReply, publishPrefs, firstComment, commentOverrides])
  const platformOf = (id: string) => connectors.find((connector) => connector.id === id)?.platform

  // One part's media as its network takes it: a post's rules, and where a part
  // goes out as a comment (2+, or every part of an answer to a received
  // comment) the catalog's `comment_media` too (Facebook's one photo, no
  // video), as the server's preflight refuses it.
  const partMediaError = useCallback((connector: ConnectorResponse, group: AttachmentKinds, part: number | undefined): string | null =>
    mediaRulesError(intl, connector, group, part) ??
    ((part ?? 1) > 1 || isReply ? commentMediaError(intl, connector.platform, group, part) : null),
  // The rules are the network registry's: recompute when it arrives.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  [intl, isReply, networks])

  // Only block over the hard ceiling when scheduling/publishing — a plain draft
  // can hold over-limit text the user intends to trim before it goes out.
  const scheduledContentLengthValid = [...selectedScheduleAccounts].filter((id) => variantConnectionIds.has(id)).every((id) => {
    const connector = connectors.find((item) => item.id === id)
    const parts = effectivePartsFor(id)
    return !!connector && !multipartTextError(intl, connector, parts, blankRootOk(connector.platform, parts))
  })

  // Part 1's uploaded attachments of an account's parts: what its post type's
  // shape rule reads (an image's size, read in the browser when its row has none).
  const sizeOf = useMediaSizes(isThread ? liveThreadMedia : liveNewPostMedia)
  const firstPartItems = useCallback((parts: PartInput[]): PostMedia[] => (isThread
    ? (parts[0]?.mediaIds ?? []).map((id) => threadMediaById.get(id)).filter((item): item is PostMedia => !!item)
    : liveNewPostMedia), [isThread, threadMediaById, liveNewPostMedia])

  // What each picked TikTok account allows now: a choice it no longer takes or a video
  // over its own limit is named here, never first at send.
  const creators = useTikTokCreators(connectors
    .filter((account) => account.platform === "tiktok" && (variantConnectionIds.has(account.id) || account.id === newPostConnectionId))
    .map((account) => account.id))

  // What the network's catalog entry asks before it takes the post, for any
  // network alike: what the account's post type takes (media it needs on the
  // first part, how many, their shape, comments) and each setting the user must
  // pick (required with no default).
  const networkRequirementIssue = useCallback((connector: ConnectorResponse, firstPart: AttachmentKinds, parts: PartInput[]): RequirementIssue | null => {
    const media = (message: string): RequirementIssue => ({ message, code: "network_media" })
    const setting = (message: string): RequirementIssue => ({ message, code: "network_setting" })
    const values = settingsValues(settingsForConnection(connector.id))
    // None chosen, part 1's media decide it, as at send (Instagram's 2+ a carousel).
    const type = postTypeFor(connector, values.post_type, firstPart.images + firstPart.videos,
      firstPart.images && !firstPart.videos ? "image" : firstPart.videos && !firstPart.images ? "video" : undefined)
    const needsMedia = mediaRequiredError(intl, connector.platform, firstPart, type, values.post_type)
    if (needsMedia) return media(needsMedia)
    const imageType = imageTypeError(intl, connector.platform, partsImageMimes(parts))
    if (imageType) return media(imageType)
    const maxHashtags = hashtagLimit(connector.platform)
    if (maxHashtags !== null && countHashtags(parts[0]?.content ?? "") > maxHashtags) {
      return {
        message: intl.formatMessage(
          { id: "composer.validation.too_many_hashtags", defaultMessage: "{network} takes at most {count} hashtags in a caption" },
          { network: networkName(connector.platform), count: maxHashtags },
        ),
        part: 1,
      }
    }
    // The post's comment goes only to accounts whose network takes one, as the send decides
    // (`post_plan`): YouTube or TikTok beside Instagram just doesn't get it.
    const shared = takesCapability(accountCapabilityState(connector, "first_comment")) ? firstComment : ""
    const comment = (commentOverrides[connector.id] ?? shared).trim()
    const typeIssue = postTypeIssue(intl, connector.platform, type, {
      kinds: firstPart, items: firstPartItems(parts), sizeOf, hasComments: parts.length > 1 || !!comment,
    })
    if (typeIssue) return setting(typeIssue)
    const rules = mediaRules(connector.platform)
    const groups = isThread ? parts.map((part) => part.mediaIds.map((id) => threadMediaById.get(id))) : [liveNewPostMedia]
    for (const [index, items] of groups.entries()) {
      for (const item of items) {
        // An audio file's size is its own rule's (`audioRulesError`).
        if (!item || !rules || item.mediaType === "audio") continue
        const kind = index === 0 ? type : null
        const video = item.mediaType === "video"
        const imageLimit = item.mimeType === "image/gif" ? rules.max_gif_bytes ?? rules.max_image_bytes : rules.max_image_bytes
        const max = video ? (kind?.max_video_bytes ?? rules.max_video_bytes) : imageLimit
        const target = [networkName(connector.platform), kind && postTypeLabel(intl, connector.platform, kind)].filter(Boolean).join(" ")
        if (max && item.fileSize > max) return media(intl.formatMessage(
          { id: "composer.validation.file_size", defaultMessage: "{target} accepts {file} up to {mb} MB." },
          { target, file: item.fileName, mb: wholeMb(max) },
        ))
        const seconds = kind?.max_video_seconds ?? rules.max_video_seconds
        if (video && seconds && item.durationSeconds && item.durationSeconds > seconds) return media(intl.formatMessage(
          { id: "composer.validation.file_duration", defaultMessage: "{target} accepts videos up to {duration}." },
          { target, duration: durationLabel(intl, seconds) },
        ))
      }
    }
    const settingsContext = {
      isThread, hasMedia: firstPart.images + firstPart.videos > 0, postType: type?.id, lastPending: lastPending(connector.id),
    }
    const missing = settingIssue(intl, connector.platform, settingsSchema(connector.platform), values, settingsContext)
    if (missing) return setting(missing)
    const refused = tiktokAccountIssue(intl, creators[connector.id]?.value, values, firstPartItems(parts)[0])
    return refused ? setting(refused) : null
    // The rules are the network registry's: recompute when it arrives.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [intl, settingsForConnection, lastPending, creators, isThread, commentOverrides, firstComment, firstPartItems, sizeOf, partsImageMimes, networks, threadMediaById, liveNewPostMedia])

  // Each map's `parts` names the part (1-based) an error is about, where it is
  // about one: the footer's blocker line focuses it.
  const publishTargets = useMemo(() => {
    const errors: Record<string, string> = {}
    const parts: Record<string, number> = {}
    const codes: Record<string, string> = {}
    for (const id of selectedPublishAccounts) {
      const connector = connectors.find((item) => item.id === id)
      if (!connector) {
        errors[id] = intl.formatMessage({ id: "composer.validation.account_unavailable", defaultMessage: "Channel is no longer available" })
        continue
      }
      const accountParts = effectivePartsFor(id)
      const textIssue = multipartTextIssue(intl, connector, accountParts, blankRootOk(connector.platform, accountParts))
      if (textIssue) {
        errors[id] = textIssue.message
        if (textIssue.part) parts[id] = textIssue.part
        if (textIssue.code) codes[id] = textIssue.code
        continue
      }
      const permission = permissionFor(connector, accountParts.length)
      if (permission) {
        errors[id] = permission.message
        continue
      }
      const groups = isThread ? partAttachmentKinds(accountParts) : [attachmentKinds]
      const mediaIssue = firstPartIssue(groups, (group, part) => partMediaError(connector, group, part), isThread)
      if (mediaIssue) {
        errors[id] = mediaIssue.message
        parts[id] = mediaIssue.part ?? 1
        continue
      }
      const catalogIssue = networkRequirementIssue(connector, groups[0] ?? attachmentKinds, accountParts)
      if (catalogIssue) {
        errors[id] = catalogIssue.message
        if (catalogIssue.part) parts[id] = catalogIssue.part
        if (catalogIssue.code) codes[id] = catalogIssue.code
        continue
      }
      if (connector.platform === "bluesky" && blockedBlueskyIds.has(id)) {
        errors[id] = intl.formatMessage(
          { id: "composer.validation.bluesky_video_too_large", defaultMessage: "Bluesky doesn't accept videos over {mb} MB" },
          { mb: wholeMb(blueskyVideoMax ?? 0) },
        )
        continue
      }
      if (connector.platform === "threads" && threadsVideoError) {
        errors[id] = threadsVideoError
        continue
      }
      if (connector.platform === "tiktok" && tiktokVideoError) {
        errors[id] = tiktokVideoError
        continue
      }
      const storedGhost = settingsForConnection(id).isGhost
      if (connector.platform === "threads" && storedGhost) {
        if (accountParts.length > 1) {
          errors[id] = intl.formatMessage({ id: "composer.validation.threads_ghost_multipart", defaultMessage: "Threads ghost posts cannot be multipart" })
        } else if (attachmentKinds.images + attachmentKinds.videos > 0) {
          errors[id] = intl.formatMessage({ id: "composer.validation.threads_ghost_text_only", defaultMessage: "Threads ghost posts are text-only" })
        }
      }
    }
    return { errors, parts, codes }
  }, [
    intl,
    selectedPublishAccounts,
    connectors,
    effectivePartsFor, permissionFor,
    blockedBlueskyIds,
    blueskyVideoMax,
    attachmentKinds,
    isThread,
    partAttachmentKinds,
    partMediaError,
    settingsForConnection,
    networkRequirementIssue,
    threadsVideoError,
    tiktokVideoError,
    blankRootOk,
  ])
  const publishTargetErrors = publishTargets.errors
  const invalidPublishTargetIds = useMemo(
    () => new Set(Object.keys(publishTargetErrors)),
    [publishTargetErrors],
  )

  const scheduleTargets = useMemo(() => {
    const errors: Record<string, string> = {}
    const parts: Record<string, number> = {}
    const codes: Record<string, string> = {}
    for (const id of selectedScheduleAccounts) {
      const connector = connectors.find((item) => item.id === id)
      if (!connector) continue
      // A delivery that already went out (or is going out right now) is not
      // validated again — the current draft has nothing to do with what it
      // published, and letting it fail here blocked saving the whole plan.
      const existing = existingRows[id]
      if (isSentDelivery(existing, schedules[id])) continue
      const accountParts = effectivePartsFor(id)
      const textIssue = multipartTextIssue(intl, connector, accountParts, blankRootOk(connector.platform, accountParts))
      if (textIssue) {
        errors[id] = textIssue.message
        if (textIssue.part) parts[id] = textIssue.part
        if (textIssue.code) codes[id] = textIssue.code
        continue
      }
      const storedGhost = settingsForConnection(id).isGhost
      if (connector.platform === "threads" && storedGhost && accountParts.length > 1) {
        errors[id] = intl.formatMessage({ id: "composer.validation.threads_ghost_multipart", defaultMessage: "Threads ghost posts cannot be multipart" })
        continue
      }
      if (scheduleModeForAccount(id) === "reminder") continue
      const permission = permissionFor(connector, accountParts.length)
      if (permission) {
        errors[id] = permission.message
        continue
      }
      const groups = isThread ? partAttachmentKinds(accountParts) : [attachmentKinds]
      const mediaIssue = firstPartIssue(groups, (group, part) => partMediaError(connector, group, part), isThread)
      const catalogIssue = mediaIssue ? null : networkRequirementIssue(connector, groups[0] ?? attachmentKinds, accountParts)
      if (mediaIssue) {
        errors[id] = mediaIssue.message
        parts[id] = mediaIssue.part ?? 1
      } else if (catalogIssue) {
        errors[id] = catalogIssue.message
        if (catalogIssue.part) parts[id] = catalogIssue.part
        if (catalogIssue.code) codes[id] = catalogIssue.code
      } else if (connector.platform === "bluesky") {
        if (blockedBlueskyIds.has(id)) {
          errors[id] = intl.formatMessage(
          { id: "composer.validation.bluesky_video_too_large", defaultMessage: "Bluesky doesn't accept videos over {mb} MB" },
          { mb: wholeMb(blueskyVideoMax ?? 0) },
        )
        }
      } else if (connector.platform === "threads" && threadsVideoError) {
        errors[id] = threadsVideoError
      } else if (connector.platform === "tiktok" && tiktokVideoError) {
        errors[id] = tiktokVideoError
      } else {
        if (
          connector.platform === "threads" && storedGhost &&
          attachmentKinds.images + attachmentKinds.videos > 0
        ) {
          errors[id] = intl.formatMessage({ id: "composer.validation.threads_ghost_text_only", defaultMessage: "Threads ghost posts are text-only" })
        }
      }
    }
    return { errors, parts, codes }
  }, [
    intl,
    scheduleModeForAccount,
    selectedScheduleAccounts,
    connectors,
    existingRows,
    effectivePartsFor, permissionFor,
    attachmentKinds,
    isThread,
    partAttachmentKinds,
    partMediaError,
    blockedBlueskyIds,
    blueskyVideoMax,
    settingsForConnection,
    networkRequirementIssue,
    threadsVideoError,
    tiktokVideoError,
    blankRootOk,
  ])
  const scheduleTargetErrors = scheduleTargets.errors
  const scheduleMediaValid = Object.keys(scheduleTargetErrors).length === 0

  const publishTargetsValid = selectedPublishAccounts.size > 0 &&
    invalidPublishTargetIds.size === 0

  // The copies whose part 1 may be blank (`blankRootCopyIds`).
  const destinationIds = variantConnectionIds.size > 0
    ? [...variantConnectionIds]
    : newPostConnectionId ? [newPostConnectionId] : []
  const blankRootCopies = blankRootCopyIds(
    destinationIds, canonicalParts(), partsOverrides, contentOverrides, (id, parts) => blankRootOk(platformOf(id), parts),
  )
  const copyFilled = (parts: PartInput[], blankRoot: boolean) =>
    parts.length > 0 &&
    parts.length <= 25 &&
    parts.every((part, index) => !!part.content.trim() || (index === 0 && blankRoot))
  const contentValid =
    copyFilled(canonicalParts(), blankRootCopies.has("shared")) &&
    // An account the post already went to keeps its copy as it was sent.
    Object.entries(partsOverrides).every(([id, parts]) =>
      (postConnectionIds.has(id) && !variantConnectionIds.has(id)) || copyFilled(parts, blankRootCopies.has(id)))
  // A selected schedule is a real delivery target even though the old
  // schedule-mode toggle no longer exists. Keep its platform limits out of the
  // plain-draft path, but enforce them for every schedule/reminder action.
  const scheduledDeliveryContentValid = contentValid && scheduledContentLengthValid
  const allScheduleEntriesValid = useMemo(() => {
    // Nothing selected is a valid plan only when there are existing rows to
    // drop — otherwise the user could never save "remove this delivery", which
    // is the only way to retire a failed one from the composer.
    if (selectedScheduleAccounts.size === 0) return Object.keys(existingRows).length > 0
    const now = new Date()
    for (const id of selectedScheduleAccounts) {
      const s = schedules[id]
      if (!s?.date || !s?.time) return false
      // Only rows we're about to write (new or rescheduled) must be in the
      // future — leave already-published/unchanged rows alone. Compared as
      // instants: the backend's "…:00Z" and our "…:00.000Z" are one moment, and
      // a string compare made every untouched row block the save.
      const iso = scheduleToIso(s)
      if (!iso) return false
      if (isScheduleWrite(existingRows[id], iso) && new Date(iso) <= now) return false
    }
    return true
    // `minute`: a time that passed since the last edit is judged again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedScheduleAccounts, schedules, existingRows, minute])

  // True when a row we'd write (new or rescheduled) is now at/before the
  // current instant — re-checked at submit time against a fresh `now`.
  const hasPastScheduleWrite = (now: Date = new Date()): boolean => {
    for (const id of selectedScheduleAccounts) {
      const s = schedules[id]
      if (!s?.date || !s?.time) continue
      const iso = scheduleToIso(s)
      if (!iso) continue
      if (isScheduleWrite(existingRows[id], iso) && new Date(iso) <= now) return true
    }
    return false
  }

  return {
    permissionFor, targetPlatforms, blockedBlueskyIds, hasBlueskyVideoBlock, charSoftLimit, hasTargetPlatform, targetConnectors,
    sharedTextUnused, publishTargetErrors, invalidPublishTargetIds, scheduleTargetErrors, scheduleMediaValid,
    publishTargetParts: publishTargets.parts, scheduleTargetParts: scheduleTargets.parts,
    publishTargetCodes: publishTargets.codes, scheduleTargetCodes: scheduleTargets.codes,
    publishTargetsValid, contentValid, scheduledDeliveryContentValid, allScheduleEntriesValid,
    hasPastScheduleWrite, blankRootCopies,
  }
}
