"use client"

import { useEffect, useRef, useState } from "react"
import type { IntlShape } from "react-intl"
import { NetworkSettingsPanel } from "@/components/post/NetworkSettingsPanel"
import { settingsPatch, settingsValues } from "@/components/post/ComposerNetworkSettings"
import { settingsPayload, type ComposerPlatformSettings } from "@/components/post/useComposerPlatformSettings"
import { missingChoices, settingFieldLabel, settingFields, type SettingsContext } from "@/components/post/networkSettingsSchema"
import { settingsSchema } from "@/lib/networkLimits"
import { platformName } from "@/lib/platformNames"
import type { ConnectionPlatformSettingsInput } from "@/services/posts"
import type { ConnectorResponse } from "@/types/connector"
import type { SessionPost } from "@/types/session"
import { TikTokDeclaration } from "@/components/post/TikTokDeclaration"
import { isBranded } from "@/components/post/tiktokAccount"
import { withLastChoices } from "@/services/lastSettings"
import type { MediaKind, PostMedia } from "@/types/post"

/** A typed setting (a topic, a title) is saved once the typing pauses. */
const SAVE_AFTER_MS = 700

/** One account's settings on a chat card, by the composer's fields (`hydratePlatformSettings`). */
export function cardAccountSettings(
  post: Pick<SessionPost, "perConnectionSettings" | "topicTag" | "communityId" | "shareWithFollowers" | "isGhost">,
  accountId: string,
  mainId: string | null,
  /** What the account last went out with: what the post leaves unset takes it (`lastSettings.ts`). */
  last?: Record<string, unknown>,
): ComposerPlatformSettings {
  const entry = post.perConnectionSettings?.[accountId]
  // The post's own fields belong to its main account only (`effective_connection_settings`).
  const main = accountId === mainId
  return {
    topicTag: entry?.topicTag ?? (main ? post.topicTag : null) ?? null,
    communityId: entry?.communityId ?? (main ? post.communityId : null) ?? null,
    shareWithFollowers: entry?.shareWithFollowers ?? (main ? post.shareWithFollowers : true) ?? true,
    isGhost: entry?.isGhost ?? (main ? post.isGhost : false) ?? false,
    networkSettings: withLastChoices(entry?.networkSettings ?? {}, last),
  }
}

/**
 * Why an account's settings hold its post back: a field its network needs and
 * has no default for (a Pinterest board, a YouTube privacy), named; else null.
 */
export function missingSettingReason(
  intl: Pick<IntlShape, "formatMessage">,
  connector: Pick<ConnectorResponse, "platform">,
  settings: ComposerPlatformSettings,
  context: SettingsContext,
): string | null {
  const missing = missingChoices(connector.platform, settingsSchema(connector.platform), settingsValues(settings), context)[0]
  if (!missing) return null
  return intl.formatMessage(
    { id: "posts.card.setting_missing", defaultMessage: "{network}: choose {field}" },
    { network: platformName(connector.platform), field: settingFieldLabel(intl, connector.platform, missing) },
  )
}

/**
 * The chat card's settings strip: always under its text, each
 * account's network settings as the composer has them (`NetworkSettingsPanel`,
 * collapsed, opened on its chevron) — a Community on X, a topic and Ghost post on
 * Threads, a board on Pinterest — of the account shown: the card's one, or with
 * several the version tab picked (its tabs switch the version and its settings).
 * Each change is saved to that account (`connectionPlatformSettings`); a typed one
 * once the typing pauses, and any left when the card goes away.
 */
export function SessionPostSettingsPanel({
  account,
  post,
  mainId,
  context,
  itemCount,
  mediaKind,
  media,
  last,
  disabled = false,
  missing = {},
  openRequest,
  save,
  onEdit,
}: {
  /** The account shown: the card's one, or its version tab's. */
  account: ConnectorResponse
  post: Pick<SessionPost, "perConnectionSettings" | "topicTag" | "communityId" | "shareWithFollowers" | "isGhost">
  mainId: string | null
  context: SettingsContext
  itemCount?: number
  mediaKind?: MediaKind
  /** Part 1's attachments (TikTok's cover is one of them). */
  media?: PostMedia[]
  /** The account's last choices, for what the post leaves unset. */
  last?: Record<string, unknown>
  disabled?: boolean
  /** Accounts a required setting is missing on, by why: said on the strip. */
  missing?: Record<string, string>
  /** An issue sent the user here: each new `n` opens this account's strip (or it opens shown, its tab just picked). */
  openRequest?: { accountId: string; n: number }
  save: (accountId: string, settings: ConnectionPlatformSettingsInput) => Promise<unknown>
  /** An account's settings as changed and not saved yet; null once the post holds them again. */
  onEdit?: (accountId: string, settings: ComposerPlatformSettings | null) => void
}) {
  // Changes not saved yet, by account: shown at once, saved after a pause.
  const [edits, setEdits] = useState<Record<string, ComposerPlatformSettings>>({})
  const timers = useRef<Record<string, ReturnType<typeof setTimeout>>>({})
  const pending = useRef<Record<string, ComposerPlatformSettings>>({})
  const saveRef = useRef(save)
  const onEditRef = useRef(onEdit)
  const platformsRef = useRef<Record<string, string>>({})
  useEffect(() => {
    saveRef.current = save
    onEditRef.current = onEdit
  }, [save, onEdit])

  const flush = (accountId: string) => {
    clearTimeout(timers.current[accountId])
    delete timers.current[accountId]
    const next = pending.current[accountId]
    if (!next) return
    delete pending.current[accountId]
    const platform = platformsRef.current[accountId]
    const payload = settingsPayload(platform, next)
    if (!payload) return
    void saveRef.current(accountId, payload).finally(() => {
      // The saved post now holds it: the card reads it from there again.
      if (!pending.current[accountId]) {
        setEdits((previous) => Object.fromEntries(Object.entries(previous).filter(([id]) => id !== accountId)))
        onEditRef.current?.(accountId, null)
      }
    })
  }
  // Closing the panel (or the card going away) saves what is still waiting.
  useEffect(() => () => {
    for (const id of Object.keys(pending.current)) flush(id)
  }, [])

  const current = edits[account.id] ?? cardAccountSettings(post, account.id, mainId, last)
  const onChange = (patch: Record<string, unknown>) => {
    if (disabled) return
    const next = { ...current, ...settingsPatch(current, patch) }
    const id = account.id
    platformsRef.current[id] = account.platform
    setEdits((previous) => ({ ...previous, [id]: next }))
    onEdit?.(id, next)
    pending.current[id] = next
    clearTimeout(timers.current[id])
    timers.current[id] = setTimeout(() => flush(id), SAVE_AFTER_MS)
  }

  return (
    <div data-testid="session-post-settings" onClick={(e) => e.stopPropagation()}>
      {/* Collapsed, its summary in the row; a field it needs and lacks is said there too and
          opens it once by itself (`NetworkSettingsPanel`). */}
      <NetworkSettingsPanel
        key={account.id}
        connector={account}
        values={settingsValues(current)}
        onChange={onChange}
        context={context}
        lockedFields={disabled ? new Set(settingFields(account.platform, settingsSchema(account.platform)).map((field) => field.name)) : undefined}
        itemCount={itemCount}
        mediaKind={mediaKind}
        media={media}
        extraSummary={missing[account.id] ? [missing[account.id]] : undefined}
        openRequest={openRequest?.accountId === account.id ? openRequest.n : 0}
        defaultOpen={openRequest?.accountId === account.id}
      >
        {account.platform === "tiktok" && <TikTokDeclaration branded={isBranded(current.networkSettings)} />}
      </NetworkSettingsPanel>
    </div>
  )
}
