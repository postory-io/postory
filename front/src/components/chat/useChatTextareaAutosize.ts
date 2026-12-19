"use client"

import { useCallback, useEffect, type RefObject } from "react"
import { autoSizeTextarea } from "@/lib/autoSizeTextarea"

/** Chat inputs cap their height and use JS sizing even in field-sizing browsers. */
export function useChatTextareaAutosize(ref: RefObject<HTMLTextAreaElement | null>, message: string) {
  const resize = useCallback(() => autoSizeTextarea(ref.current, { maxHeight: 500 }), [ref])
  useEffect(() => {
    resize()
    const id = requestAnimationFrame(resize)
    return () => cancelAnimationFrame(id)
  }, [message, resize])
}
