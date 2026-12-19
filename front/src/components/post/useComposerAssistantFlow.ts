import { useCallback, useEffect, useMemo } from "react"
import { counterState } from "@/components/post/NetworkCounters"
import { accountCharHardLimit } from "@/components/post/sessionPostLimits"
import type { ComposerSplitActionsStage } from "@/components/post/composerContext"

/** A context-aware suggestion chip of the assistant column, above its actions. */
export type AssistantSuggestion =
  | "write_about" | "from_link" | "thread_about"
  | "selection_rewrite" | "selection_shorten" | "selection_fix"
  | "adapt_each"

/**
 * The suggestions for what the post is now: an empty post gets starters, a
 * selection gets actions on just that text, and a copy that does not fit some
 * of several channels gets "Adapt for each channel".
 */
export function assistantSuggestions({ empty, selection, isThread, part, channelCount, misfitCount }: {
  empty: boolean
  selection: string
  isThread: boolean
  /** The one part picked: Adapt for each channel writes the whole copy, so it waits. */
  part?: number | null
  channelCount: number
  misfitCount: number
}): AssistantSuggestion[] {
  if (empty) return ["write_about", "from_link", "thread_about"]
  const chips: AssistantSuggestion[] = []
  if (selection && !isThread) chips.push("selection_rewrite", "selection_shorten", "selection_fix")
  if (!part && channelCount > 1 && misfitCount > 0) chips.push("adapt_each")
  return chips
}

/**
 * The assistant's flow across the composer: which channels the copy does not
 * fit, the suggestions, a counter's one-click "Shorten for X with AI", and the
 * per-opening state reset.
 */
export function useComposerAssistantFlow(ctx: ComposerSplitActionsStage) {
  const {
    open, variantConnectors, effectivePartsFor, activeCopyTarget, setActiveCopyTarget, setSharedCopyPinned,
    setAssistantOpen, pendingCut, setPendingCut, assistantBusy, runAssistantCut, setAssistantKept,
    setAiVersionIds, setAssistantStarter, displayedContent, assistantSelection, isThread, setAssistantSource,
    assistantPart, setAssistantPart,
  } = ctx

  // A new opening keeps nothing of the last one's assistant flow.
  useEffect(() => {
    setAssistantKept(null)
    setAiVersionIds(new Set())
    setPendingCut(null)
    setAssistantStarter(null)
    setAssistantSource("api")
    setAssistantPart(null)
  }, [open, setAssistantSource, setAssistantPart])

  // The channels whose copy is past what they are written for (amber or red counter).
  const misfitConnectors = useMemo(() => variantConnectors.filter((connector) => counterState({
    connector, parts: effectivePartsFor(connector.id).map((part) => part.content),
  }).tone !== "ok"), [variantConnectors, effectivePartsFor])

  const suggestions = assistantSuggestions({
    empty: !displayedContent.trim() && !isThread,
    selection: assistantSelection,
    isThread,
    part: assistantPart,
    channelCount: variantConnectors.length,
    misfitCount: misfitConnectors.length,
  })

  // A counter's "Shorten for X with AI": that channel's copy (its tab, when the
  // post has several), Cut to what it is written for, in the assistant.
  const shortenForChannel = useCallback((connectionId: string) => {
    const connector = variantConnectors.find((item) => item.id === connectionId)
    if (!connector) return
    const limit = accountCharHardLimit(connector)
    if (!Number.isFinite(limit)) return
    const several = variantConnectors.length > 1
    if (several && activeCopyTarget !== connectionId) {
      setSharedCopyPinned(false)
      setActiveCopyTarget(connectionId)
    }
    setAssistantOpen(true)
    setPendingCut({ connectionId: several ? connectionId : null, limit, armed: false })
  }, [variantConnectors, activeCopyTarget, setSharedCopyPinned, setActiveCopyTarget, setAssistantOpen, setPendingCut])

  // Run once the channel's copy is the active one, a render after the switch (so
  // the run reads the new context, whose conversation the switch started anew).
  useEffect(() => {
    if (!pendingCut || assistantBusy) return
    if (pendingCut.connectionId && activeCopyTarget !== pendingCut.connectionId) return
    if (!pendingCut.armed) {
      setPendingCut({ ...pendingCut, armed: true })
      return
    }
    setPendingCut(null)
    // The counter is about the channel's whole copy, whatever part is picked.
    runAssistantCut(pendingCut.limit, null)
  }, [pendingCut, activeCopyTarget, assistantBusy, runAssistantCut, setPendingCut])

  return { misfitConnectors, assistantSuggestionKinds: suggestions, shortenForChannel }
}
