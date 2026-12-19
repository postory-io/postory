"use client"

import { useState, useEffect, useCallback, type RefObject } from "react"

interface TextSelectionState {
  selectedText: string
  rect: { top: number; left: number; width: number } | null
  clearSelection: () => void
}

/**
 * Detects text selection inside a textarea.
 * @param textareaRef - the textarea element to read selection from
 * @param cardRef - a wider container (e.g. PostCard) — mouseup anywhere inside it (or document) still captures the selection
 */
export function useTextSelection(
  textareaRef: RefObject<HTMLTextAreaElement | null>,
  cardRef: RefObject<HTMLElement | null>,
): TextSelectionState {
  const [selectedText, setSelectedText] = useState("")
  const [rect, setRect] = useState<{ top: number; left: number; width: number } | null>(null)

  const clearSelection = useCallback(() => {
    setSelectedText("")
    setRect(null)
    const textarea = textareaRef.current
    if (textarea) {
      textarea.setSelectionRange(textarea.selectionStart, textarea.selectionStart)
    }
  }, [textareaRef])

  useEffect(() => {
    const textarea = textareaRef.current
    if (!textarea) return

    const isTouchDevice = () => "ontouchstart" in window

    let mouseDownInTextarea = false

    const handleMouseDown = (e: MouseEvent) => {
      // Track whether the drag started inside the textarea
      mouseDownInTextarea = textarea.contains(e.target as Node)
      if (mouseDownInTextarea) {
        setSelectedText("")
        setRect(null)
      } else {
        // Clicked outside the textarea — hide the button
        // (unless the click is on the floating edit button itself, which uses preventDefault)
        const target = e.target as HTMLElement
        if (!target.closest("[data-floating-edit-button]")) {
          setSelectedText("")
          setRect(null)
        }
      }
    }

    // Listen on document so we catch mouseup even when cursor drifts outside
    const handleMouseUp = (e: MouseEvent) => {
      if (!mouseDownInTextarea) return
      mouseDownInTextarea = false

      const mouseX = e.clientX
      const mouseY = e.clientY

      // Wait a frame so selectionStart/End are updated
      requestAnimationFrame(() => {
        const { selectionStart, selectionEnd, value } = textarea
        if (selectionStart === selectionEnd) {
          setSelectedText("")
          setRect(null)
          return
        }

        const text = value.substring(selectionStart, selectionEnd).trim()
        if (!text) {
          setSelectedText("")
          setRect(null)
          return
        }

        setSelectedText(text)
        // Position is pre-offset so FloatingEditButton can use it directly
        setRect({ top: mouseY - 36, left: mouseX, width: 0 })
      })
    }

    // Handle keyboard-based selection (Shift+arrows, Ctrl+Shift+arrows, etc.)
    const handleKeyUp = (e: KeyboardEvent) => {
      if (!e.shiftKey && e.key !== "Shift") return

      requestAnimationFrame(() => {
        const { selectionStart, selectionEnd, value } = textarea
        if (selectionStart === selectionEnd) {
          setSelectedText("")
          setRect(null)
          return
        }

        const text = value.substring(selectionStart, selectionEnd).trim()
        if (!text) {
          setSelectedText("")
          setRect(null)
          return
        }

        // For keyboard selection, position above the textarea
        const textareaRect = textarea.getBoundingClientRect()
        setSelectedText(text)
        setRect({
          top: textareaRect.top - 36,
          left: textareaRect.left + textareaRect.width / 2,
          width: 0,
        })
      })
    }

    // Mobile: selectionchange fires when selection changes in any input/textarea
    // This is the only reliable way to detect selection on touch devices
    let selectionChangeTimer: ReturnType<typeof setTimeout> | null = null
    const handleSelectionChange = () => {
      // Only needed on touch devices; desktop uses mouseup/keyup
      if (!isTouchDevice()) return
      if (document.activeElement !== textarea) return

      if (selectionChangeTimer) clearTimeout(selectionChangeTimer)
      selectionChangeTimer = setTimeout(() => {
        const { selectionStart, selectionEnd, value } = textarea
        if (selectionStart === selectionEnd) {
          setSelectedText("")
          setRect(null)
          return
        }

        const text = value.substring(selectionStart, selectionEnd).trim()
        if (!text) {
          setSelectedText("")
          setRect(null)
          return
        }

        setSelectedText(text)
        // On mobile, position below the textarea to avoid conflict with the
        // native browser selection toolbar (which appears above the selection)
        const textareaRect = textarea.getBoundingClientRect()
        setRect({
          top: textareaRect.bottom + 8,
          left: textareaRect.left + textareaRect.width / 2,
          width: textareaRect.width,
        })
      }, 300)
    }

    // Mobile: hide button when textarea loses focus (e.g. user taps elsewhere)
    const handleBlur = () => {
      if (!isTouchDevice()) return
      // Small delay to allow the button's pointerdown to fire before clearing
      setTimeout(() => {
        if (document.activeElement !== textarea) {
          setSelectedText("")
          setRect(null)
        }
      }, 200)
    }

    document.addEventListener("mousedown", handleMouseDown)
    document.addEventListener("mouseup", handleMouseUp)
    textarea.addEventListener("keyup", handleKeyUp)
    document.addEventListener("selectionchange", handleSelectionChange)
    textarea.addEventListener("blur", handleBlur)

    return () => {
      document.removeEventListener("mousedown", handleMouseDown)
      document.removeEventListener("mouseup", handleMouseUp)
      textarea.removeEventListener("keyup", handleKeyUp)
      document.removeEventListener("selectionchange", handleSelectionChange)
      textarea.removeEventListener("blur", handleBlur)
      if (selectionChangeTimer) clearTimeout(selectionChangeTimer)
    }
  }, [textareaRef, cardRef])

  return { selectedText, rect, clearSelection }
}
