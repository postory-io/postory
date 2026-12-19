"use client"

import { useEffect, useRef, useState } from "react"
import { cardAccountSettings } from "@/components/post/SessionPostSettingsPanel"
import { settingsPayload } from "@/components/post/useComposerPlatformSettings"
import { postTypes, settingsSchema } from "@/lib/networkLimits"
import type { ConnectionPlatformSettingsInput } from "@/services/posts"
import type { ConnectorResponse } from "@/types/connector"
import type { SessionPost } from "@/types/session"

/** The title typed on the card, as the card's host hands it to `ContentCard`. */
export interface CardTitle {
  value: string
  maxLength?: number
  onChange: (value: string) => void
  onSave: () => void
}

function maxLengthOf(platform: string, field: string): number | undefined {
  const schema = (settingsSchema(platform)?.properties as Record<string, { maxLength?: number; anyOf?: { maxLength?: number }[] }> | undefined)?.[field]
  return schema?.maxLength ?? schema?.anyOf?.find((option) => option.maxLength)?.maxLength
}

/**
 * A chat card's title edited where it is read (with the description open, the title opens too):
 * the shown account's `title_field` setting (a YouTube video's, a Pin's), saved to that account on blur as the
 * settings strip saves it. `account` undefined: nothing to edit here.
 */
export function useCardTitle({ post, account, mainId, save }: {
  post: Pick<SessionPost, "perConnectionSettings" | "topicTag" | "communityId" | "shareWithFollowers" | "isGhost">
  account: ConnectorResponse | undefined
  mainId: string | null
  save: (accountId: string, settings: ConnectionPlatformSettingsInput) => Promise<boolean>
}) {
  const field = account ? postTypes(account.platform).find((type) => type.title_field)?.title_field : null
  // Typed and not saved yet.
  const [draft, setDraft] = useState<{ accountId: string; platform: string; field: string; value: string } | null>(null)
  const draftRef = useRef(draft)
  const saving = useRef<Promise<boolean> | null>(null)
  const latest = useRef({ post, mainId, save })
  useEffect(() => {
    latest.current = { post, mainId, save }
  })

  const put = (next: typeof draft) => {
    draftRef.current = next
    setDraft(next)
  }

  const flush = async (): Promise<boolean> => {
    if (saving.current) {
      if (!(await saving.current)) return false
    }
    const typed = draftRef.current
    if (!typed) return true
    const { post, mainId, save } = latest.current
    const current = cardAccountSettings(post, typed.accountId, mainId)
    if (typed.value.trim() === String(current.networkSettings?.[typed.field] ?? "")) {
      put(null)
      return true
    }
    const payload = settingsPayload(typed.platform, {
      ...current, networkSettings: { ...current.networkSettings, [typed.field]: typed.value.trim() },
    })
    if (!payload) return true
    const pending = save(typed.accountId, payload).then((saved) => {
      // A failed save keeps what was typed: the next blur or action sends it again.
      if (saved && draftRef.current === typed) put(null)
      return saved
    })
    saving.current = pending
    try {
      return await pending
    } finally {
      if (saving.current === pending) saving.current = null
    }
  }
  // The posts sheet closing unmounts the card with no blur: what is typed is still saved.
  const flushRef = useRef(flush)
  useEffect(() => {
    flushRef.current = flush
  })
  useEffect(() => () => {
    void flushRef.current()
  }, [])

  const stored = account && field
    ? String(cardAccountSettings(post, account.id, mainId).networkSettings?.[field] ?? "")
    : ""
  const title: CardTitle | undefined = account && field ? {
    value: draft?.accountId === account.id ? draft.value : stored,
    maxLength: maxLengthOf(account.platform, field),
    onChange: (value) => put({ accountId: account.id, platform: account.platform, field, value }),
    onSave: () => void flush(),
  } : undefined

  /** The post's settings with what is typed here, for the composer opened before the save lands. */
  const withDraft = (settings: SessionPost["perConnectionSettings"]): SessionPost["perConnectionSettings"] => {
    const typed = draftRef.current
    if (!typed) return settings
    const entry = settings?.[typed.accountId]
    return { ...settings, [typed.accountId]: { ...entry, networkSettings: { ...entry?.networkSettings, [typed.field]: typed.value.trim() } } }
  }

  return { title, flush, withDraft }
}
