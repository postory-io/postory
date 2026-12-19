import { useCallback, useEffect, useMemo } from "react"
import { reconcileActiveCopyTarget } from "@/components/post/postVariantState"
import { resolveAccountParts } from "@/lib/accountParts"
import type { PartInput } from "@/types/post"
import type { ComposerAssistantStage } from "@/components/post/composerContext"

export function useComposerVariants(ctx: ComposerAssistantStage) {
  const {
    open, connectors, initialActiveConnectionId, initialCopyConnectionId, newPostContent, setHasPendingEdits, isThread,
    threadPartsRef, selectedPublishAccounts, contentOverrides, setContentOverrides, partsOverrides,
    setPartsOverrides, setThreadEditorRevision, activeCopyTarget, setActiveCopyTarget,
    sharedCopyPinned, didFocusInitialCopyRef, activeCopyContent, setCopyContent,
    selectedScheduleAccounts, newPostMedia,
  } = ctx
  const initialCopyId = initialCopyConnectionId ?? initialActiveConnectionId

  // The selected channels: the plan's destinations (Publish now holds them while its confirm is open).
  const variantConnectionIds = useMemo(() => {
    const ids = new Set<string>([
      ...selectedPublishAccounts,
      ...selectedScheduleAccounts,
    ])
    return ids
  }, [selectedPublishAccounts, selectedScheduleAccounts])

  const variantConnectors = useMemo(
    () => connectors.filter((connector) => variantConnectionIds.has(connector.id)),
    [connectors, variantConnectionIds],
  )

  // Every account that has its own copy. A THREAD version lives only in
  // partsOverrides, so anything that asks "does this account have a version?"
  // has to read the union or thread versions become invisible.
  const versionedCopyIds = useMemo(
    () => new Set([...Object.keys(contentOverrides), ...Object.keys(partsOverrides)]),
    [contentOverrides, partsOverrides],
  )

  const effectiveContentFor = useCallback(
    (connectionId: string) => (
      partsOverrides[connectionId]?.[0]?.content
      ?? contentOverrides[connectionId]
      ?? newPostContent
    ),
    [partsOverrides, contentOverrides, newPostContent],
  )

  const canonicalParts = useCallback((): PartInput[] => {
    if (isThread && threadPartsRef.current.length > 0) {
      return threadPartsRef.current
    }
    return [{
      content: newPostContent,
      mediaIds: newPostMedia.map((item) => item.id),
    }]
  }, [isThread, newPostContent, newPostMedia])

  // What one account really gets (`resolveAccountParts`, the server's rule): a network that posts
  // one part takes part 1 of a shared thread, with part 1's media, until it has its own version.
  const effectivePartsFor = useCallback(
    (connectionId: string): PartInput[] => {
      const canonical = canonicalParts()
      const legacyOverride = contentOverrides[connectionId]
      return resolveAccountParts(canonical, {
        parts: partsOverrides[connectionId],
        text: legacyOverride !== undefined ? { content: legacyOverride, mediaIds: canonical[0]?.mediaIds ?? [] } : undefined,
      }, connectors.find((connector) => connector.id === connectionId)?.platform)
    },
    [partsOverrides, contentOverrides, canonicalParts, connectors],
  )

  const displayedContent = activeCopyContent

  const updateDisplayedContent = (value: string) => {
    setCopyContent(activeCopyTarget, value)
  }

  useEffect(() => {
    const nextTarget = reconcileActiveCopyTarget(
      variantConnectionIds,
      versionedCopyIds,
      activeCopyTarget,
      sharedCopyPinned,
    )
    if (nextTarget !== activeCopyTarget) setActiveCopyTarget(nextTarget)
  }, [activeCopyTarget, variantConnectionIds, versionedCopyIds, sharedCopyPinned])

  // Calendar renders one card per scheduled account. Opening a card lands on
  // that account's tab only when the account has its own version; an account
  // that inherits the shared text (and a one-channel post) opens on "All
  // channels", where the text can be typed at once — the inherited tab is
  // read-only until "Edit only for". Decided once per open, when the clicked
  // account is among the plan's channels: the plan is read after the post's
  // versions are hydrated (useComposerLifecycle), so the set is never the empty
  // one of an opening still loading.
  useEffect(() => {
    if (!open) {
      didFocusInitialCopyRef.current = false
      return
    }
    if (didFocusInitialCopyRef.current || !initialCopyId) return
    if (!variantConnectionIds.has(initialCopyId)) return
    didFocusInitialCopyRef.current = true
    if (versionedCopyIds.has(initialCopyId)) setActiveCopyTarget(initialCopyId)
  }, [open, initialCopyId, variantConnectionIds, versionedCopyIds])

  const resetContentOverride = (connectionId: string) => {
    setHasPendingEdits(true)
    setContentOverrides((previous) => {
      const next = { ...previous }
      delete next[connectionId]
      return next
    })
    setPartsOverrides((previous) => {
      const next = { ...previous }
      delete next[connectionId]
      return next
    })
    setThreadEditorRevision((value) => value + 1)
  }

  return {
    variantConnectionIds, variantConnectors, versionedCopyIds,
    effectiveContentFor, canonicalParts, effectivePartsFor, displayedContent,
    updateDisplayedContent, resetContentOverride,
  }
}
