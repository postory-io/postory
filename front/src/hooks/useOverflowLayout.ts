"use client"

import * as React from "react"

interface UseOverflowLayoutOptions {
  /** IDs that are always visible (e.g. "mode"). Cannot overflow. */
  fixedIds: string[]
  /** IDs that can be pushed into overflow when space is tight. */
  overflowIds: string[]
  /** When true, the "More" button is always shown even if everything fits. */
  alwaysShowMore?: boolean
}

interface UseOverflowLayoutResult {
  /** Attach to the flex container that holds the visible items. */
  containerRef: React.RefObject<HTMLDivElement | null>
  /** Attach to the hidden "More" button used for measurement. */
  measureMoreRef: React.RefObject<HTMLDivElement | null>
  /** Call from ref callbacks on each item (fixed + overflow) in the measurement row. */
  setItemRef: (id: string, node: HTMLDivElement | null) => void
  /** The overflow IDs that currently fit inline. */
  visibleIds: string[]
  /** Whether the "More" button should be displayed. */
  showMore: boolean
}

export function useOverflowLayout({
  fixedIds,
  overflowIds: givenOverflowIds,
  alwaysShowMore = false,
}: UseOverflowLayoutOptions): UseOverflowLayoutResult {
  const containerRef = React.useRef<HTMLDivElement>(null)
  const measureMoreRef = React.useRef<HTMLDivElement>(null)
  const itemRefs = React.useRef<Record<string, HTMLDivElement | null>>({})
  const [visibleIds, setVisibleIds] = React.useState<string[]>(givenOverflowIds)
  const [showMore, setShowMore] = React.useState(false)

  const fixedIdKey = React.useMemo(() => fixedIds.join("|"), [fixedIds])
  const stableFixedIds = React.useMemo(
    () => (fixedIdKey ? fixedIdKey.split("|") : []),
    [fixedIdKey]
  )
  // By content, as the fixed ones: a caller that rebuilds its array each render would lay out forever.
  const overflowIdKey = React.useMemo(() => givenOverflowIds.join("|"), [givenOverflowIds])
  const overflowIds = React.useMemo(
    () => (overflowIdKey ? overflowIdKey.split("|") : []),
    [overflowIdKey]
  )

  // Reset visible set when overflow items change
  React.useEffect(() => {
    const nextIds = overflowIdKey ? overflowIdKey.split("|") : []
    setVisibleIds(nextIds)
    setShowMore(false)
  }, [overflowIdKey, alwaysShowMore])

  const setItemRef = React.useCallback((id: string, node: HTMLDivElement | null) => {
    itemRefs.current[id] = node
  }, [])

  const getOuterWidth = React.useCallback((element: HTMLElement | null) => {
    if (!element) return 0
    const style = window.getComputedStyle(element)
    const marginLeft = Number.parseFloat(style.marginLeft || "0") || 0
    const marginRight = Number.parseFloat(style.marginRight || "0") || 0
    return element.getBoundingClientRect().width + marginLeft + marginRight
  }, [])

  const getGap = React.useCallback((element: HTMLElement) => {
    const style = window.getComputedStyle(element)
    const gapValue = style.columnGap && style.columnGap !== "normal" ? style.columnGap : style.gap
    const parsed = Number.parseFloat(gapValue || "0")
    return Number.isFinite(parsed) ? parsed : 0
  }, [])

  const calculateLayout = React.useCallback(() => {
    const container = containerRef.current
    if (!container) return

    const gap = getGap(container)
    const containerWidth = container.getBoundingClientRect().width
    const moreWidth = getOuterWidth(measureMoreRef.current)

    // Compute total fixed width
    let fixedWidth = 0
    for (let i = 0; i < stableFixedIds.length; i++) {
      const w = getOuterWidth(itemRefs.current[stableFixedIds[i]])
      if (w === 0) return // not measured yet
      fixedWidth += (i > 0 ? gap : 0) + w
    }

    if (moreWidth === 0) return // not measured yet

    if (overflowIds.length === 0) {
      const canFitMore = alwaysShowMore
        ? fixedWidth + (stableFixedIds.length > 0 ? gap : 0) + moreWidth <= containerWidth + 0.5
        : false
      setVisibleIds([])
      setShowMore(canFitMore)
      return
    }

    const overflowWidths = overflowIds.map((id) => ({
      id,
      width: getOuterWidth(itemRefs.current[id]),
    }))
    if (overflowWidths.some((item) => item.width === 0)) return // not measured yet

    // Check if everything fits
    const gapBefore = stableFixedIds.length > 0 ? gap : 0
    const allItemsWidth =
      fixedWidth +
      overflowWidths.reduce((total, item, i) => total + (i === 0 ? gapBefore : gap) + item.width, 0) +
      (alwaysShowMore ? gap + moreWidth : 0)

    if (allItemsWidth <= containerWidth + 0.5) {
      setVisibleIds(overflowIds)
      setShowMore(alwaysShowMore)
      return
    }

    // Greedy fit
    const visible: string[] = []
    let usedWidth = fixedWidth

    for (let index = 0; index < overflowWidths.length; index += 1) {
      const current = overflowWidths[index]
      const hasRemainingAfterCurrent = index < overflowWidths.length - 1
      const gapBeforeCurrent = (usedWidth > 0 || stableFixedIds.length > 0) ? gap : 0
      const widthWithCurrent = usedWidth + gapBeforeCurrent + current.width
      const willNeedMore = alwaysShowMore || hasRemainingAfterCurrent
      const widthWithCurrentAndMore = willNeedMore
        ? widthWithCurrent + gap + moreWidth
        : widthWithCurrent

      if (widthWithCurrentAndMore <= containerWidth + 0.5) {
        visible.push(current.id)
        usedWidth = widthWithCurrent
      } else {
        break
      }
    }

    const hasHiddenItems = visible.length < overflowWidths.length
    const shouldShowMore = alwaysShowMore || hasHiddenItems

    if (shouldShowMore) {
      let totalVisibleWidth = fixedWidth
      for (const id of visible) {
        const width = overflowWidths.find((item) => item.id === id)?.width ?? 0
        totalVisibleWidth += gap + width
      }

      while (visible.length > 0 && totalVisibleWidth + gap + moreWidth > containerWidth + 0.5) {
        const removedId = visible.pop()
        if (!removedId) break
        const removedWidth = overflowWidths.find((item) => item.id === removedId)?.width ?? 0
        totalVisibleWidth -= gap + removedWidth
      }

      // If even fixed + more doesn't fit, hide "More"
      const fixedPlusMore = fixedWidth + (stableFixedIds.length > 0 ? gap : 0) + moreWidth
      if (fixedPlusMore > containerWidth + 0.5) {
        setVisibleIds([])
        setShowMore(false)
        return
      }
    }

    setVisibleIds(visible)
    setShowMore(shouldShowMore)
  }, [stableFixedIds, overflowIds, getOuterWidth, getGap, alwaysShowMore])

  // Layout on first render
  React.useLayoutEffect(() => {
    const frame = requestAnimationFrame(() => {
      calculateLayout()
    })
    return () => cancelAnimationFrame(frame)
  }, [calculateLayout, overflowIdKey])

  // ResizeObserver for container and items
  React.useEffect(() => {
    const container = containerRef.current
    if (!container) return

    const observer = new ResizeObserver(() => {
      calculateLayout()
    })
    observer.observe(container)

    for (const id of stableFixedIds) {
      const el = itemRefs.current[id]
      if (el) observer.observe(el)
    }
    for (const id of overflowIds) {
      const el = itemRefs.current[id]
      if (el) observer.observe(el)
    }
    if (measureMoreRef.current) observer.observe(measureMoreRef.current)

    return () => observer.disconnect()
  }, [calculateLayout, overflowIdKey, stableFixedIds, overflowIds])

  // Re-measure after font loading
  React.useEffect(() => {
    const fonts = document.fonts
    if (!fonts?.ready) return
    let isCancelled = false
    fonts.ready.then(() => {
      if (!isCancelled) calculateLayout()
    })
    return () => { isCancelled = true }
  }, [calculateLayout])

  const stableVisibleIds = React.useMemo(
    () => overflowIds.filter((id) => visibleIds.includes(id)),
    [overflowIds, visibleIds]
  )

  return {
    containerRef,
    measureMoreRef,
    setItemRef,
    visibleIds: stableVisibleIds,
    showMore,
  }
}
