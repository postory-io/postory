"use client"

import { useCallback, useEffect, useRef, useState, type MutableRefObject } from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { ThreadComposer, type ThreadComposerHandle } from "@/components/post/ThreadComposer"
import type { ConnectorResponse } from "@/types/connector"
import type { PartInput, PostMedia } from "@/types/post"

/** Idle ms after a change before it is saved, as the shared thread's autosave. */
const AUTOSAVE_MS = 1500

/** Two versions carry the same words, part for part. */
export function sameParts(a: string[], b: string[]): boolean {
  return a.length === b.length && a.every((part, index) => part.trim() === b[index].trim())
}

/** The parts a save writes: an empty part at the end (a "+" not typed in) is no part. */
export function writtenParts(parts: string[]): string[] {
  let end = parts.length
  while (end > 0 && !parts[end - 1].trim()) end -= 1
  return parts.slice(0, end)
}

/**
 * How a save runs: `flush` before an act that reads the saved version (a tab switch, Queue) —
 * it says what holds it; `blur` says a failed save only; `idle` (the autosave) says nothing.
 */
type SaveMode = "flush" | "blur" | "idle"

export interface VersionEditorHandle {
  /** Saves what is typed and not saved yet; false when it can't (an empty part, a failed save, a running turn). */
  flush: () => Promise<boolean>
  /** The parts as typed now, saved or not. */
  read: () => string[]
  addPart: () => void
  /** Drops what is typed and not saved ("Use shared text again"), once a save under way has landed; true when any save went through here. */
  discard: () => Promise<boolean>
  /** The card is going away (the posts sheet closing): saves what is typed, an empty part left out. */
  leave: () => void
}

/**
 * An account's own version on its tab of the chat card, edited as the composer edits a channel's:
 * the thread's part cards — format, emoji, mentions, count against that account's
 * limit, move, remove, add — with the shared parts' media read-only by position. It saves as the
 * shared thread does (idle, blur, leaving), one save at a time, and its own save coming back
 * changes nothing on screen.
 */
export function SessionVersionEditor({ account, platform, parts, seed, media, mediaCap, locked, switching, onSave, onLive, handleRef }: {
  account: ConnectorResponse
  platform: string | null | undefined
  /** The version as stored (or the shared text a fresh copy starts from). */
  parts: string[]
  /** What it opens with in place of `parts` (a "+" on a one-post version: its text and an empty part). */
  seed?: string[]
  media: (index: number) => PostMedia[]
  mediaCap?: number
  /** The agent's turn runs (or the card can't save): shown, not typed in, nothing saved until it ends. */
  locked: boolean
  /** A tab switch is saving: not typed in meanwhile. */
  switching: boolean
  /** Saves the parts; false when the save failed (the typed text stays for a retry). `quiet`: says nothing then. */
  onSave: (parts: string[], options: { quiet: boolean }) => Promise<boolean>
  /** The parts as typed, on every change. */
  onLive: (parts: string[]) => void
  handleRef: MutableRefObject<VersionEditorHandle | null>
}) {
  const { formatMessage } = useIntl()
  const [draft, setDraft] = useState(seed ?? parts)
  const [seen, setSeen] = useState(parts)
  // The saves sent from here: one coming back must not undo what was typed since.
  const [sent, setSent] = useState<string[][]>([])
  // Another change (a reply, a revert) replaces the text — a new composer — only when nothing is typed over it.
  const [revision, setRevision] = useState(0)
  if (!sameParts(seen, parts)) {
    setSeen(parts)
    const own = sent.findIndex((save) => sameParts(save, parts))
    if (own >= 0) setSent(sent.slice(own + 1))
    else if (!sameParts(writtenParts(draft), writtenParts(parts)) && sameParts(writtenParts(draft), writtenParts(seen))) {
      setDraft(parts)
      setRevision(revision + 1)
    }
  }

  const composerRef = useRef<ThreadComposerHandle>(null)
  const draftRef = useRef(draft)
  // The parts known saved: what the post holds, or the last save that went through.
  const savedRef = useRef(parts)
  const inflight = useRef<{ task: Promise<boolean>; told: boolean } | null>(null)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const wrote = useRef(false)
  const gone = useRef(false)
  const lockedRef = useRef(locked)
  const onSaveRef = useRef(onSave)
  useEffect(() => {
    savedRef.current = parts
  }, [parts])
  useEffect(() => {
    onSaveRef.current = onSave
  })

  const stopTimer = () => {
    if (timer.current) clearTimeout(timer.current)
    timer.current = null
  }
  const isDirty = () => !sameParts(writtenParts(draftRef.current), writtenParts(savedRef.current))

  const write = (next: string[], quiet: boolean): Promise<boolean> => {
    setSent((previous) => [...previous, next])
    const task = (async () => {
      const ok = await onSaveRef.current(next, { quiet })
      if (ok) {
        savedRef.current = next
        wrote.current = true
      } else setSent((previous) => previous.filter((save) => save !== next))
      return ok
    })()
    const entry = { task, told: !quiet }
    inflight.current = entry
    return task.finally(() => {
      if (inflight.current === entry) inflight.current = null
    })
  }

  const persist = async (mode: SaveMode): Promise<boolean> => {
    stopTimer()
    // One save at a time, in order: a later one never lands under an earlier one.
    while (inflight.current) {
      const { task, told } = inflight.current
      // Its failure was said already: this act stops there; a silent one is tried again.
      if (!(await task) && told) return false
    }
    if (!isDirty()) return true
    if (lockedRef.current) {
      if (mode === "flush") {
        toast.warning(formatMessage({ id: "post_studio.post.save_during_generation", defaultMessage: "Can't save while generation is running. Try when it finishes." }))
      }
      return false
    }
    const next = writtenParts(draftRef.current)
    if (next.length === 0 || next.some((part) => !part.trim())) {
      if (mode === "flush") {
        toast.error(formatMessage({ id: "post_studio.thread.empty_part", defaultMessage: "Fill in or remove the empty post in the thread." }))
      }
      return false
    }
    return write(next, mode === "idle")
  }
  const persistRef = useRef(persist)
  useEffect(() => {
    persistRef.current = persist
  })

  const scheduleSave = useCallback(() => {
    if (timer.current) clearTimeout(timer.current)
    timer.current = null
    if (lockedRef.current || gone.current) return
    timer.current = setTimeout(() => {
      timer.current = null
      void persistRef.current("idle")
    }, AUTOSAVE_MS)
  }, [])
  // Typed before the agent's turn and not saved yet: saved once it ends.
  useEffect(() => {
    lockedRef.current = locked
    scheduleSave()
  }, [locked, scheduleSave])
  useEffect(() => {
    gone.current = false
    return () => {
      gone.current = true
      if (timer.current) clearTimeout(timer.current)
    }
  }, [])

  const handleChange = (inputs: PartInput[]) => {
    const texts = inputs.map((part) => part.content)
    draftRef.current = texts
    setDraft(texts)
    onLive(texts)
    if (isDirty()) scheduleSave()
  }

  useEffect(() => {
    const handle: VersionEditorHandle = {
      flush: () => persist("flush"),
      read: () => writtenParts(draftRef.current),
      addPart: () => composerRef.current?.addPart(),
      discard: async () => {
        stopTimer()
        while (inflight.current) await inflight.current.task
        draftRef.current = savedRef.current
        setDraft(savedRef.current)
        setRevision((value) => value + 1)
        return wrote.current
      },
      leave: () => {
        stopTimer()
        const next = draftRef.current.filter((part) => part.trim())
        if (next.length === 0 || sameParts(next, writtenParts(savedRef.current))) return
        void (async () => {
          while (inflight.current) await inflight.current.task
          if (!sameParts(next, writtenParts(savedRef.current))) await onSaveRef.current(next, { quiet: false })
        })()
      },
    }
    handleRef.current = handle
    return () => {
      if (handleRef.current === handle) handleRef.current = null
    }
  })

  return (
    <div
      data-testid="session-post-version-text"
      onBlur={() => { void persist("blur") }}
    >
      <ThreadComposer
        key={revision}
        ref={composerRef}
        postId={null}
        platform={platform ?? null}
        mediaCap={mediaCap}
        userName={account.platform_username}
        userAvatarUrl={account.platform_avatar_url}
        verifiedType={account.verified_type}
        initialParts={draft.map((content, index) => ({ content, media: media(index) }))}
        onChange={handleChange}
        alwaysExpanded
        firstPartIdentity
        mediaEditable={false}
        mediaSharedReason={formatMessage({ id: "composer.toolbar.media_shared", defaultMessage: "Media is shared by every channel: add it under All channels" })}
        mentionConnectionId={account.id}
        counterConnectors={[account]}
        disabled={locked || switching}
      />
    </div>
  )
}
