"use client"

import { useCallback, useRef, useState, type Dispatch, type SetStateAction } from "react"

/**
 * Composer admission must see the first drop before React commits a second
 * drop in the same turn. Keep the adapter's model and rendered state together.
 * Read the ref only in event/async callbacks, never to render the UI.
 */
export function useUploadModelState<State>(initial: State | (() => State)) {
  const [value, render] = useState(initial)
  const model = useRef(value)
  const update: Dispatch<SetStateAction<State>> = useCallback((next) => {
    const value = typeof next === "function"
      ? (next as (previous: State) => State)(model.current)
      : next
    model.current = value
    render(value)
  }, [])
  return [value, update, model] as const
}
