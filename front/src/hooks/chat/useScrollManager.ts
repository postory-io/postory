import { useRef, useEffect, useCallback, useState } from "react"

// "Back at the bottom": the user scrolled down to within this many pixels of the end.
const STICK_TO_BOTTOM_THRESHOLD = 80
// What the user starts at the end of the chat — their own message, a photo being drawn, a video being made —
// brings the view back down and follows it, even after a small scroll up.
const FOLLOW_SELECTOR = '[data-message-id="pending-user"], [data-chat-follow]'

/**
 * Auto-scroll manager for the chat: it follows everything the chat adds while the user sits at the bottom, and
 * leaves a reader who scrolled up where they are.
 *
 * Refs:
 *  - `scrollAreaRef` → the scrollable container (its scrollTop; its own height is observed too: a header that
 *    wraps or a keyboard that opens keeps the end in view).
 *  - `contentRef`    → the MESSAGES wrapper INSIDE it (NOT the input): every growth there — a new message,
 *    streaming text, a card, an image or video loading in — follows the bottom while following.
 *  - `composerRef`   → the sticky composer: when it grows while following, the view follows, so it never
 *    covers the last message.
 *
 * Following turns OFF only when the USER scrolls up: a scroll event whose scrollTop went up while the content
 * did not shrink and the viewport did not grow (those clamps move scrollTop too). Our own `scrollToBottom` only
 * ever moves down, so no time window is needed to tell it apart.
 * Following turns
 * back ON when the user returns to the bottom, sends a message, or starts something at the end of the chat
 * (`[data-chat-follow]`: PendingGradient, the placeholder of a photo being drawn or a video being made).
 *
 * `following` / `newBelow` drive the chat's "jump to the latest" button: shown while not following, with a dot
 * once something was added below.
 */
export function useScrollManager() {
  const scrollAreaRef = useRef<HTMLDivElement | null>(null)
  const mutationObserverRef = useRef<MutationObserver | null>(null)
  const resizeObserverRef = useRef<ResizeObserver | null>(null)
  const composerObserverRef = useRef<ResizeObserver | null>(null)
  const areaObserverRef = useRef<ResizeObserver | null>(null)

  // Whether we keep pinning the view to the bottom as content grows.
  const stickToBottomRef = useRef(true)
  // The container's geometry at the last scroll we saw or made: tells a user's scroll up from a clamp.
  const lastRef = useRef<{ top: number; height: number; client: number } | null>(null)
  const [following, setFollowing] = useState(true)
  const [newBelow, setNewBelow] = useState(false)

  const setStick = useCallback((value: boolean) => {
    stickToBottomRef.current = value
    setFollowing(value)
    if (value) setNewBelow(false)
  }, [])

  const remember = useCallback((el: HTMLElement) => {
    lastRef.current = { top: el.scrollTop, height: el.scrollHeight, client: el.clientHeight }
  }, [])

  const scrollToBottom = useCallback((smooth = false) => {
    const el = scrollAreaRef.current
    if (!el) return
    if (smooth) {
      el.scrollTo({ top: el.scrollHeight, behavior: "smooth" })
    } else {
      el.scrollTop = el.scrollHeight
      remember(el)
    }
  }, [remember])

  const handleScroll = useCallback(() => {
    const el = scrollAreaRef.current
    if (!el) return
    const last = lastRef.current
    const userUp =
      !!last && el.scrollTop < last.top - 1 && el.scrollHeight >= last.height && el.clientHeight <= last.client
    const distFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight
    if (userUp) setStick(false)
    else if (distFromBottom <= STICK_TO_BOTTOM_THRESHOLD) setStick(true)
    remember(el)
  }, [remember, setStick])

  /** The "jump to the latest" button: glide down and follow again. */
  const jumpToBottom = useCallback(() => {
    setStick(true)
    scrollToBottom(true)
  }, [scrollToBottom, setStick])

  const disconnect = useCallback(() => {
    mutationObserverRef.current?.disconnect()
    mutationObserverRef.current = null
    resizeObserverRef.current?.disconnect()
    resizeObserverRef.current = null
  }, [])

  /** An added follow node sits within the last screen of content — not a card far up the chat. */
  const nearEnd = useCallback((node: Element) => {
    const area = scrollAreaRef.current
    if (!area?.getBoundingClientRect) return true
    const box = node.getBoundingClientRect()
    const bottomInContent = box.bottom - area.getBoundingClientRect().top + area.scrollTop
    return area.scrollHeight - bottomInContent <= area.clientHeight
  }, [])

  const observeContent = useCallback(
    (element: HTMLElement) => {
      disconnect()

      // 1) The user's own message, or something they started at the end of the chat → follow it.
      const mo = new MutationObserver((mutations) => {
        for (const mutation of mutations) {
          if (mutation.type !== "childList") continue
          for (const node of mutation.addedNodes) {
            if (node.nodeType !== Node.ELEMENT_NODE) continue
            const el = node as Element
            const target = el.matches?.(FOLLOW_SELECTOR) ? el : el.querySelector?.(FOLLOW_SELECTOR)
            if (!target) continue
            if (target.matches('[data-message-id="pending-user"]') || nearEnd(target)) {
              setStick(true)
              requestAnimationFrame(() => scrollToBottom(false))
              return
            }
          }
        }
      })
      mo.observe(element, { childList: true, subtree: true })
      mutationObserverRef.current = mo

      // 2) Content height changes — new messages, streaming text, AND images/videos/link previews loading in
      //    after mount (a MutationObserver can't see those late layout growths; a ResizeObserver can).
      //    rAF-deferred to avoid the "ResizeObserver loop" warning.
      let lastHeight = -1
      const ro = new ResizeObserver((entries) => {
        const height = entries.at(-1)?.contentRect.height ?? -1
        // The first observation is the baseline; a shrink (a card collapsing) is no news below.
        const grew = lastHeight >= 0 && height > lastHeight
        lastHeight = height
        if (stickToBottomRef.current) requestAnimationFrame(() => scrollToBottom(false))
        else if (grew) setNewBelow(true)
      })
      ro.observe(element)
      resizeObserverRef.current = ro
    },
    [disconnect, nearEnd, scrollToBottom, setStick],
  )

  const setScrollAreaRef = useCallback(
    (element: HTMLDivElement | null) => {
      scrollAreaRef.current = element
      areaObserverRef.current?.disconnect()
      areaObserverRef.current = null
      if (!element) return
      remember(element)
      // The viewport itself shrinking (a header row wraps, a keyboard opens) keeps the end in view.
      const ro = new ResizeObserver(() => {
        if (stickToBottomRef.current) requestAnimationFrame(() => scrollToBottom(false))
      })
      ro.observe(element)
      areaObserverRef.current = ro
    },
    [remember, scrollToBottom],
  )

  const setContentRef = useCallback(
    (element: HTMLDivElement | null) => {
      if (element) {
        observeContent(element)
      } else {
        disconnect()
      }
    },
    [observeContent, disconnect],
  )

  const setComposerRef = useCallback(
    (element: HTMLElement | null) => {
      composerObserverRef.current?.disconnect()
      composerObserverRef.current = null
      if (!element) return
      const ro = new ResizeObserver(() => {
        if (stickToBottomRef.current) requestAnimationFrame(() => scrollToBottom(false))
      })
      ro.observe(element)
      composerObserverRef.current = ro
    },
    [scrollToBottom],
  )

  useEffect(() => {
    return () => {
      disconnect()
      composerObserverRef.current?.disconnect()
      composerObserverRef.current = null
      areaObserverRef.current?.disconnect()
      areaObserverRef.current = null
    }
  }, [disconnect])

  return {
    scrollAreaRef: setScrollAreaRef,
    contentRef: setContentRef,
    composerRef: setComposerRef,
    handleScroll,
    scrollToBottom,
    jumpToBottom,
    following,
    newBelow,
  }
}
