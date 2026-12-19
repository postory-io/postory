import { useEffect, useRef } from "react"

import { clearUnsent, flushUnsent, readUnsent, writeUnsent } from "@/lib/unsentDraft"

/** The composer whose unsent message is kept (`unsentKey`). */
export interface UnsentComposer {
  key: string | null
  /** Words the page put there, not the user: kept only once edited. */
  seed?: string | null
  /** A send is going out: the emptied field keeps its text until the host clears it or puts it back. */
  sending?: boolean
}

/**
 * Keeps a composer's typed message while it is unsent: put back once,
 * after mount and only into an empty field; saved as it changes; removed when the
 * field empties. `held`: the words of a card's turn, unedited — never saved, so a
 * Recreate or Regenerate does not come back as a message.
 */
export function useUnsentDraft(
  { key, seed = null, sending = false }: UnsentComposer,
  { message, setMessage, held }: { message: string; setMessage: (message: string) => void; held: boolean },
): void {
  // Once per composer, StrictMode's second run included: by then a seed may be in the field.
  const triedRef = useRef<string | null>(null)
  useEffect(() => {
    if (!key || triedRef.current === key) return
    triedRef.current = key
    if (message.trim()) return
    const text = readUnsent(key)
    if (text) setMessage(text)
  }, [key, message, setMessage])

  // The composer that held words here: only then does an empty field mean "cleared".
  const filledRef = useRef<string | null>(null)
  useEffect(() => {
    if (!key) return
    if (!message.trim()) {
      if (filledRef.current !== key || sending) return
      filledRef.current = null
      clearUnsent(key)
      return
    }
    filledRef.current = key
    if (!held && message !== seed) writeUnsent(key, message)
  }, [key, message, seed, held, sending])

  useEffect(() => {
    if (!key) return
    const flush = () => flushUnsent(key)
    window.addEventListener("pagehide", flush)
    return () => {
      window.removeEventListener("pagehide", flush)
      flush()
    }
  }, [key])
}
