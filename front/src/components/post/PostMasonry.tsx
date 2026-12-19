"use client"

import * as React from "react"

/**
 * The posts list's cards in rows: left to right, then down, each row as tall
 * as its tallest card (the round-robin columns made the
 * order jump between cards of different heights). One column on a phone, two
 * from md, three from xl. Each call site keeps its own per-card wrapper via
 * `renderItem`.
 */
export function PostMasonry<T>({
  items,
  renderItem,
}: {
  items: T[]
  renderItem: (item: T) => React.ReactNode
}) {
  return (
    <div data-testid="posts-grid" className="grid grid-cols-1 items-start gap-4 md:grid-cols-2 xl:grid-cols-3">
      {items.map((item) => renderItem(item))}
    </div>
  )
}
