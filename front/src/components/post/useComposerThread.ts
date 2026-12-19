import { useCallback, useMemo } from "react"
import { containsLink, extractLinks, stripLinks } from "@/lib/xLinks"
import type { PartInput, PostMedia } from "@/types/post"
import type { InitialPart } from "@/hooks/useThreadComposer"
import type { ComposerPrimaryStage } from "@/components/post/composerContext"

export function useComposerThread(ctx: ComposerPrimaryStage) {
  const {
    newPostContent, setNewPostContent, setHasPendingEdits, setIsThread, isThread, threadPartsRef,
    threadComposerRef, threadMedia, threadInitialParts, setThreadInitialParts, setXLinkBlockOpen,
    contentOverrides, partsOverrides, setPartsOverrides, setThreadEditorRevision, activeCopyTarget,
    newPostMedia, syncNewPostMedia, effectiveContentFor, bumpLiveParts, setActiveCopyTarget, setSharedCopyPinned,
    variantConnectors, canonicalParts, effectivePartsFor,
  } = ctx

  const activeThreadInitialParts = useMemo<InitialPart[]>(() => {
    const canonical = threadPartsRef.current.length > 0
      ? threadPartsRef.current
      : [{ content: newPostContent, mediaIds: newPostMedia.map((item) => item.id) }]
    const selected = activeCopyTarget === "shared"
      ? canonical
      : partsOverrides[activeCopyTarget]
        ?? (contentOverrides[activeCopyTarget] !== undefined
          ? [{
              content: contentOverrides[activeCopyTarget],
              mediaIds: canonical[0]?.mediaIds ?? [],
            }]
          : canonical)
    const media = [
      ...newPostMedia,
      ...threadMedia,
      ...threadInitialParts.flatMap((part) => part.media),
    ]
    const mediaById = new Map(media.map((item) => [item.id, item]))
    return selected.map((part, index) => ({
      ...(activeCopyTarget === "shared" && part.id ? { segmentId: part.id } : {}),
      // Waits belong to the shared parts; an account's version reads them, never sets them.
      ...(activeCopyTarget === "shared" && part.delaySeconds !== undefined
        ? { delaySeconds: part.delaySeconds }
        : {}),
      content: part.content,
      media: (canonical[index]?.mediaIds ?? [])
        .map((id) => mediaById.get(id))
        .filter((item): item is PostMedia => !!item),
    }))
  }, [
    activeCopyTarget,
    partsOverrides,
    contentOverrides,
    newPostContent,
    newPostMedia,
    threadMedia,
    threadInitialParts,
  ])

  const handleThreadChange = useCallback((parts: PartInput[]) => {
    if (activeCopyTarget === "shared") {
      const previous = threadPartsRef.current
      if (
        parts.length !== previous.length ||
        parts.some((part, index) =>
          part.content !== previous[index]?.content ||
          (part.delaySeconds ?? null) !== (previous[index]?.delaySeconds ?? null) ||
          part.mediaIds.join(",") !== previous[index]?.mediaIds.join(",")
        )
      ) setHasPendingEdits(true)
      threadPartsRef.current = parts
      setNewPostContent(parts[0]?.content ?? "")
      bumpLiveParts()
      return
    }
    // A channel's version is made and undone on purpose (its tab's buttons):
    // matching the shared text for a moment never drops it.
    const original = threadPartsRef.current.length > 0
      ? threadPartsRef.current
      : [{ content: newPostContent, mediaIds: newPostMedia.map((item) => item.id) }]
    const previous = partsOverrides[activeCopyTarget] ?? original
    if (
      parts.length !== previous.length ||
      parts.some((part, index) =>
        part.content !== previous[index]?.content ||
        part.mediaIds.join(",") !== previous[index]?.mediaIds.join(",")
      )
    ) setHasPendingEdits(true)
    setPartsOverrides((previous) => ({ ...previous, [activeCopyTarget]: parts }))
  }, [activeCopyTarget, newPostContent, newPostMedia, partsOverrides])

  const handleUnthread = useCallback((survivor: PartInput) => {
    setHasPendingEdits(true)
    if (activeCopyTarget === "shared") {
      setNewPostContent(survivor.content)
      threadPartsRef.current = [survivor]
      // The single-post view reads `newPostMedia`, not the composer's media —
      // carry the survivor's attachments over or they vanish from the gallery,
      // the upload counter and every media pre-flight guard. Done even when a
      // multipart variant keeps `isThread` on: the canonical is single from here,
      // and the variant's own un-thread flips the view with no survivor in hand.
      const mediaById = new Map(
        [
          ...newPostMedia,
          ...threadMedia,
          ...threadInitialParts.flatMap((part) => part.media),
        ].map((item) => [item.id, item]),
      )
      syncNewPostMedia(
        survivor.mediaIds
          .map((id) => mediaById.get(id))
          .filter((item): item is PostMedia => !!item),
      )
      if (!Object.values(partsOverrides).some((parts) => parts.length > 1)) {
        setIsThread(false)
      }
    } else {
      setPartsOverrides((previous) => ({
        ...previous,
        [activeCopyTarget]: [survivor],
      }))
      const canonicalIsMultipart = threadPartsRef.current.length > 1
      const anotherVariantIsMultipart = Object.entries(partsOverrides).some(
        ([id, parts]) => id !== activeCopyTarget && parts.length > 1,
      )
      if (!canonicalIsMultipart && !anotherVariantIsMultipart) {
        setIsThread(false)
      }
    }
    setThreadEditorRevision((value) => value + 1)
  }, [
    activeCopyTarget,
    partsOverrides,
    newPostMedia,
    threadMedia,
    threadInitialParts,
    syncNewPostMedia,
  ])

  const makeThread = () => {
    setHasPendingEdits(true)
    const base: PartInput = {
      content: activeCopyTarget === "shared"
        ? newPostContent
        : effectiveContentFor(activeCopyTarget),
      mediaIds: newPostMedia.map((item) => item.id),
    }
    if (activeCopyTarget === "shared") {
      threadPartsRef.current = [base, { content: "", mediaIds: [] }]
      setThreadInitialParts([
        { content: base.content, media: newPostMedia },
        { content: "", media: [] },
      ])
    } else {
      setPartsOverrides((previous) => ({
        ...previous,
        [activeCopyTarget]: [base, { content: "", mediaIds: [] }],
      }))
      if (threadPartsRef.current.length === 0) threadPartsRef.current = [{
        content: newPostContent,
        mediaIds: newPostMedia.map((item) => item.id),
      }]
      setThreadInitialParts([{ content: newPostContent, media: newPostMedia }])
    }
    setIsThread(true)
    setThreadEditorRevision((value) => value + 1)
  }

  // X-link fix: the link(s) leave part 1 of a copy (the shared text, or an
  // account's own version) for a new part 2 right under it, part 1 keeping its
  // words and media; a single post becomes a thread. The editor shows that copy.
  // The shared text other channels take too stays as it is: the link moves in
  // each X account's own version instead (made from the shared text), so only
  // X gets the reply part.
  const convertLinkToThread = (target: string = activeCopyTarget) => {
    const canonical = canonicalParts()
    // Match resolveAccountParts: empty parts/null text inherit; an empty text
    // override still owns its copy. Only X copies may change in this action.
    const ownCopy = (id: string) => !!partsOverrides[id]?.length || contentOverrides[id] != null
    const sharedTakers = target === "shared" ? variantConnectors.filter((connector) => !ownCopy(connector.id)) : []
    const xTakers = sharedTakers.filter((connector) => connector.platform === "x").map((connector) => connector.id)
    const copies = target === "shared" && xTakers.length === 0
      ? variantConnectors.filter((connector) => connector.platform === "x" && containsLink(effectivePartsFor(connector.id)[0]?.content)).map((connector) => connector.id)
      : xTakers.length > 0 && xTakers.length < sharedTakers.length ? xTakers : [target]
    const moved: Record<string, PartInput[]> = {}
    for (const copy of copies) {
      // An account on the shared text starts its own version from all of it.
      const before = copy === "shared" ? canonical
        : ownCopy(copy) ? effectivePartsFor(copy)
          : effectivePartsFor(copy).map(({ content, mediaIds }) => ({ content, mediaIds }))
      const [first, ...rest] = before
      if (!first) continue
      const links = extractLinks(first.content)
      if (links.length === 0) continue
      const link = links.join("\n")
      const [second, ...after] = rest
      // A version saves its words only; its parts take the shared parts' media
      // by place. Under a shared thread the link opens the version's part 2, so
      // no part takes another's media; else it is a new part 2.
      moved[copy] = copy !== "shared" && canonical.length > 1 && second
        ? [
          { ...first, content: stripLinks(first.content) },
          { ...second, content: second.content.trim() ? `${link}\n\n${second.content}` : link },
          ...after,
        ]
        : [
          { ...first, content: stripLinks(first.content) },
          { content: link, mediaIds: [] },
          ...rest,
        ]
    }
    const [shown] = Object.keys(moved)
    if (!shown) return
    setHasPendingEdits(true)
    if (shown === "shared") {
      const parts = moved.shared
      const mediaById = new Map(
        [...newPostMedia, ...threadMedia, ...threadInitialParts.flatMap((part) => part.media)].map((item) => [item.id, item]),
      )
      threadPartsRef.current = parts
      setNewPostContent(parts[0].content)
      setThreadInitialParts(parts.map((part) => ({
        content: part.content,
        media: part.mediaIds.map((id) => mediaById.get(id)).filter((item): item is PostMedia => !!item),
      })))
    } else {
      setPartsOverrides((previous) => ({ ...previous, ...moved }))
      if (threadPartsRef.current.length === 0) threadPartsRef.current = canonical
      if (threadInitialParts.length === 0) setThreadInitialParts([{ content: newPostContent, media: newPostMedia }])
    }
    if (shown !== activeCopyTarget) {
      if (shown === "shared") setSharedCopyPinned(true)
      setActiveCopyTarget(shown)
    }
    setIsThread(true)
    setThreadEditorRevision((value) => value + 1)
    bumpLiveParts()
    setXLinkBlockOpen(false)
  }

  const handleAddPart = () => {
    if (isThread) {
      threadComposerRef.current?.addPart()
    } else {
      makeThread()
    }
  }

  return {
    activeThreadInitialParts, handleThreadChange, handleUnthread, convertLinkToThread,
    handleAddPart,
  }
}
