"use client"

import { useLayoutEffect, useRef, useState, type ReactNode } from "react"
import { PenLine, RotateCcw } from "lucide-react"
import { useIntl } from "react-intl"

import { Button } from "@/components/ui/button"
import { Hint } from "@/components/ui/tooltip"

import { OnePartNote } from "@/components/post/OnePartNote"
import { sameParts, SessionVersionEditor, writtenParts, type VersionEditorHandle } from "@/components/post/SessionVersionEditor"
import { StaleVersionLine } from "@/components/post/StaleVersionLine"
import { ThreadPreview } from "@/components/post/ThreadPreview"
import { resolveAccountParts, sharedPartsOf, takesPartOneOnly } from "@/lib/accountParts"
import { NetworkVersionTabs } from "@/components/studio/workspace/NetworkVersionTabs"
import { placementFor } from "@/components/studio/workspace/accountPlacement"
import type { PostVersionState, PostVersionView } from "@/components/studio/workspace/types"
import { accountCharHardLimit, accountPostLength } from "@/components/post/sessionPostLimits"
import { accountLabel } from "@/lib/platformNames"
import { postLength } from "@/lib/postLength"
import { postCharLimit, type PostMedia } from "@/types/post"
import type { ConnectorResponse } from "@/types/connector"
import type { ScheduledPost, ScheduledPostStatus } from "@/types/scheduled-post"
import type { SessionPost } from "@/types/session"

/** A delivery's status as the version tab's dot reads it. */
const DELIVERY_STATE: Partial<Record<ScheduledPostStatus, PostVersionState>> = {
  pending: "scheduled",
  reminded: "scheduled",
  publishing: "publishing",
  published: "published",
  failed: "failed",
}

/** Where the card's saved draft stands (the session GET's board read), per account it names. */
const PLACEMENT_STATE: Record<NonNullable<SessionPost["placement"]>["state"], PostVersionState> = {
  draft_saved: "draft",
  queued: "queued",
  scheduled: "scheduled",
  publishing: "publishing",
  published: "published",
  failed: "failed",
}

interface Options {
  post: SessionPost
  connectors: ConnectorResponse[]
  /** The post's main account: its version is the shared text the card edits. */
  primaryId: string | null | undefined
  scheduledRows: ScheduledPost[]
  /** Accounts a Publish now is sending to right now (the publish task, before any row or placement reads it). */
  sendingIds?: string[]
  /** Runs before the tab leaves the editable version (saves its open thread editor,
   *  which the switch unmounts); false keeps the current tab. */
  beforeLeaveEditable?: () => Promise<boolean>
  /** Each shared part's media, by position (the card's thread read): another
   *  version's part N shows part N's media, as it publishes. */
  partMedia?: PostMedia[][]
  /** Drops an account's own version: it gets the shared text again (the composer's "Use shared text again"). */
  onUseShared?: (accountId: string) => Promise<void> | void
  /** Saves an account's own version part by part (its `partsOverride`); `quiet`: a failure says nothing (the autosave). */
  onSaveParts?: (accountId: string, parts: string[], options: { quiet: boolean }) => Promise<boolean>
  /** The agent's turn runs: an own version is shown, not typed in, and saved after it; what it changed is judged
   *  once it ends (a running turn's text comes before its versions). */
  locked?: boolean
  /** Media a part takes (the card's cap), for its count. */
  mediaCap?: number
  /** The text an own one post is edited as in the card's body now (a "+" starts its parts from it). */
  bodyText?: () => string
  /** "Use shared text again" over the card's body: what is typed there goes, a save under way lands first; true when one did. */
  discardBody?: () => Promise<boolean>
  /** The card can save versions (a Studio card): "Edit only for", its edits and the shared text back. */
  canEdit?: boolean
}

export interface SessionPostVersions {
  /** The tabs and the active version's counter; undefined for a one-account post. */
  banner?: ReactNode
  /** How many accounts the post is for (set only when more than one). */
  count?: number
  /** With several accounts: the "All" tab is shown (the shared text, every account's standing). */
  shared?: boolean
  /** With several accounts: the accounts with their own version (saved, or "Edit only for" not saved yet) — the shared text no longer reaches them. */
  ownVersionIds?: string[]
  /** With several accounts: shows a tab (an account's id, or `SHARED_VERSION`) once the one left is saved; false when that save failed. */
  select?: (target: string) => Promise<boolean>
  /** A tab switch is saving the tab left: nothing is typed until the next one shows. */
  switching?: boolean
  /** With several accounts: the account tab shown — the card's footer reads that account's standing; unset on "All". */
  activeAccountId?: string
  /** An account's own one-post version, shown on its tab: the card's body edits it, saved as that account's text. */
  editingAccountId?: string
  /** The shown tab's account already went out or is going out: its text is shown read-only. */
  out?: boolean
  /** On another network's tab, that account: the card shows its name, avatar and
   *  platform, and its text read-only — `content` for one post, `slot` + `meta` for a thread;
   *  an own one post edited as parts: `slot` + `content` (its counted text), no `meta`. */
  connector?: ConnectorResponse
  content?: string
  /** With `content`: the media that one post carries (part 1's), when the card reads its parts. */
  media?: PostMedia[]
  slot?: ReactNode
  meta?: { partCount: number; totalChars: number }
  /** With `slot`: the tab's whole text as shown now, what is typed and not saved too (the card's Copy reads it). */
  liveText?: () => string
  /** An own version being edited in `slot`, as typed now (no empty part at its end): the card's limits and issues read it. */
  live?: { accountId: string; parts: string[] }
  /** An own version's media stands in its parts (`slot`), so the card draws none under them. */
  mediaInSlot?: boolean
  /** With several accounts: saves an open own-version editor; true with nothing to save, false when it can't. */
  flush?: () => Promise<boolean>
  /** The footer's "+" on an account's own version: a part more of that account's alone. Unset: the shared text's own "+". */
  addPart?: () => void
  /** Why the footer's "+" is off on the shown tab (its text can't change there); null when it is not. */
  addPartReason?: string | null
}

/** Parts a version takes (the server's `MAX_VARIANT_PARTS`). */
const MAX_VERSION_PARTS = 25

/** Extra accounts in the order drafts list them (post_variants.draft_target_ids). */
const PLATFORM_ORDER: Record<string, number> = { x: 0, threads: 1, bluesky: 2 }

/** A text's parts as one comparable key, their outer spaces aside. */
const textKey = (parts: string[]) => parts.map((part) => part.trim()).join("\u0000")

/** The "All" tab's key: the shared text every account without its own version gets. */
export const SHARED_VERSION = "shared"

/**
 * A Studio post written for several accounts (``per_connection_settings`` marks each
 * extra one with ``target``; an adapted one carries ``partsOverride``): an "All" tab
 * first, as the composer's "All channels" — the shared text, edited on
 * the card and the tab it opens on — then one tab per account with its delivery state.
 * An account's tab works as the composer's (`ComposerVersionTabs`): it shows the shared
 * text until "Edit only for @handle", then its own text, edited right there and saved
 * as that account's version, with "Use shared text again"; a version the shared text
 * changed under offers "Update to the shared text" / "Keep mine". A version already
 * sent stays read-only.
 */
export function useSessionPostVersions({ post, connectors, primaryId, scheduledRows, sendingIds = [], beforeLeaveEditable, partMedia, onUseShared, onSaveParts, canEdit = false, locked = false, mediaCap, bodyText, discardBody }: Options): SessionPostVersions {
  const { formatMessage } = useIntl()
  const [activeId, setActiveId] = useState<string>(SHARED_VERSION)
  // A switch under way: the tab left is saving, and what is typed meanwhile would land on it (
  // Threads' text typed, All clicked, the shared text typed before All showed — saved as Threads' version).
  const [switching, setSwitching] = useState(false)
  const switchingRef = useRef(false)
  // "Edit only for": accounts given their own copy of the shared text, before a save stores it.
  const [customizing, setCustomizing] = useState<ReadonlySet<string>>(new Set())
  // The shared text each own version was made from (the composer's version bases): a change since is stale.
  const [bases, setBases] = useState<Record<string, string>>({})
  // The open own-version editor (`SessionVersionEditor`): leaving its tab waits for its save, and stays on a failure.
  const editorRef = useRef<VersionEditorHandle | null>(null)
  // Its parts as typed, for the card's numbers.
  const [typed, setTyped] = useState<{ accountId: string; parts: string[] } | null>(null)
  // The tab whose own version is edited as parts while it stays open, even cut to one post; `seed`: opened by a "+".
  const [partsOpen, setPartsOpen] = useState<{ accountId: string; seed?: string[] } | null>(null)
  // Own versions whose last save here holds the shared words: the server keeps no version for them, the tab
  // stays "Edit only for" (a version is undone on purpose, as in the composer).
  const [held, setHeld] = useState<ReadonlySet<string>>(new Set())
  // The card goes away (the posts sheet closing): an open own-version editor saves what is typed. A layout
  // cleanup, before the editor's own; an editor closed on a card that stays (a version dropped) saves nothing.
  useLayoutEffect(() => () => editorRef.current?.leave(), [])
  const settings = post.perConnectionSettings ?? {}
  const sharedParts = sharedPartsOf(post)
  const sharedKey = textKey(sharedParts)
  // An account's own version (the primary's too, customized in the composer), else none.
  const ownParts = (accountId: string): string[] | undefined => {
    const own = settings[accountId]
    // `""` too: an Instagram/Facebook account's own blank caption.
    if (own?.partsOverride?.length) return own.partsOverride
    return typeof own?.contentOverride === "string" ? [own.contentOverride] : undefined
  }
  // Versions adapt only what a network needs: an own text with the shared words is the shared text.
  const savedCustom = (accountId: string) => {
    const own = ownParts(accountId)
    return !!own && !sameParts(own, sharedParts)
  }
  const savedCustomIds = Object.keys(settings).filter(savedCustom)
  // A version that came with the post is taken as made from the shared text it opened with (one seen first while
  // a turn runs: the text that turn leaves).
  const missingBases = savedCustomIds.filter((id) => bases[id] === undefined)
  if (!locked && missingBases.length > 0) {
    setBases((previous) => ({ ...previous, ...Object.fromEntries(missingBases.map((id) => [id, sharedKey])) }))
  }
  // The texts as they stood with no turn running, what the versions are judged by. A running turn's refreshes show
  // its new shared text first (the session GET lays the staged text over the board) and the versions it re-adapted
  // only once it ends, so a turn's change is one change, judged as it ends: a version whose own text
  // changed with the shared text was made from the new one, its base follows; one left as it was is stale.
  const ownKeys: Record<string, string | undefined> = {}
  for (const id of Object.keys(settings)) {
    const own = ownParts(id)
    if (own) ownKeys[id] = textKey(own)
  }
  const [settled, setSettled] = useState({ sharedKey, ownKeys })
  const ownChanged = [...new Set([...Object.keys(ownKeys), ...Object.keys(settled.ownKeys)])]
    .filter((id) => ownKeys[id] !== settled.ownKeys[id])
  if (!locked && (sharedKey !== settled.sharedKey || ownChanged.length > 0)) {
    setSettled({ sharedKey, ownKeys })
    const remade = sharedKey !== settled.sharedKey ? ownChanged.filter((id) => savedCustomIds.includes(id)) : []
    if (remade.length > 0) {
      setBases((previous) => ({ ...previous, ...Object.fromEntries(remade.map((id) => [id, sharedKey])) }))
    }
  }
  // The accounts seen with a saved own version: one whose version the server then dropped (the
  // agent's "use the shared text again", the composer) gets the shared text here too, with no
  // reload; an "Edit only for" not saved yet was never seen, so it stays.
  const [seenCustom, setSeenCustom] = useState<readonly string[]>(savedCustomIds)
  const gone = seenCustom.filter((id) => !savedCustomIds.includes(id))
  if (gone.length > 0 || savedCustomIds.some((id) => !seenCustom.includes(id))) {
    setSeenCustom(savedCustomIds)
    const dropped = gone.filter((id) => !held.has(id))
    if (dropped.length > 0) {
      setCustomizing((previous) => new Set([...previous].filter((id) => !dropped.includes(id))))
      setBases((previous) => Object.fromEntries(Object.entries(previous).filter(([id]) => !dropped.includes(id))))
    }
  }

  const platformRank = (id: string) => PLATFORM_ORDER[connectors.find((c) => c.id === id)?.platform ?? ""] ?? 9
  const extraIds = Object.keys(settings)
    .filter((id) => settings[id]?.target && id !== primaryId)
    .sort((a, b) => platformRank(a) - platformRank(b))
  if (!primaryId || extraIds.length === 0) return {}

  const custom = (accountId: string) => savedCustom(accountId) || customizing.has(accountId)
  const stale = (accountId: string) => savedCustom(accountId) && bases[accountId] !== undefined && bases[accountId] !== settled.sharedKey
  const outFor = (accountId: string) => {
    const placed = placementFor(post.placement, accountId)?.state
    return sendingIds.includes(accountId) || placed === "published" || placed === "publishing"
      || scheduledRows.some((r) => r.socialConnectionId === accountId && (r.status === "published" || r.status === "publishing"))
  }
  const versions: PostVersionView[] = [primaryId, ...extraIds].map((accountId) => {
    const connector = connectors.find((c) => c.id === accountId)
    const row = scheduledRows.find((r) => r.socialConnectionId === accountId && DELIVERY_STATE[r.status])
    const rowState = row ? DELIVERY_STATE[row.status] : undefined
    // The rows load once; the placement follows a publish or a Queue without a reload.
    // A settled row (published, failed) still names that one account's own outcome.
    const accountPlacement = placementFor(post.placement, accountId)
    const placed = accountPlacement ? PLACEMENT_STATE[accountPlacement.state] : undefined
    const settled = rowState === "published" || rowState === "failed" ? rowState : undefined
    return {
      accountId,
      // What it really gets (`resolveAccountParts`): a network that posts one part takes part 1 of a thread.
      parts: resolveAccountParts(sharedParts, { parts: ownParts(accountId) }, connector?.platform),
      state: settled ?? placed ?? rowState ?? "draft",
      charLimit: connector ? accountCharHardLimit(connector) : postCharLimit(post.contentPlatform),
      custom: custom(accountId),
    }
  })
  const accountTab = versions.find((v) => v.accountId === activeId)
  const shared = !accountTab
  // All: the shared text, edited here while the main account is not out (as its tab was before).
  // An account's tab: its own version is edited here; the shared text it inherits is read-only.
  const out = shared ? outFor(primaryId) : outFor(accountTab.accountId)
  const ownEditable = !!accountTab && accountTab.custom && !out && canEdit
  const editable = (shared && !out) || ownEditable
  const shownParts = accountTab?.parts ?? sharedParts
  const opened = partsOpen && partsOpen.accountId === accountTab?.accountId ? partsOpen : null
  // An own one post of a one-post card: the card's body edits it (saved as that account's text). A version stored
  // as parts (the composer writes some so), and any own version on a thread card, is edited as parts in the slot.
  const bodyEditing = ownEditable && !opened && shownParts.length === 1 && sharedParts.length === 1
    && !settings[accountTab.accountId]?.partsOverride?.length
  const connector = connectors.find((c) => c.id === (accountTab?.accountId ?? primaryId))
  const partsMeta = (parts: string[]) => ({
    partCount: parts.length,
    totalChars: parts.reduce((sum, part) => sum + (connector ? accountPostLength(connector, part) : postLength(post.contentPlatform, part)), 0),
  })
  const handle = accountLabel(connector ?? null)
  const useSharedLabel = formatMessage({ id: "composer.versions.use_shared", defaultMessage: "Use shared text again" })
  const editOnlyLabel = formatMessage({ id: "composer.versions.edit_only_for", defaultMessage: "Edit only for {handle}" }, { handle })
  const sharedOutLabel = formatMessage({ id: "post_studio.post.shared_out_read_only", defaultMessage: "Sent to {handle}, so the shared text can't change here." }, { handle })
  const versionOutLabel = formatMessage({ id: "post_studio.post.version_out_read_only", defaultMessage: "Sent to this channel, so its text can't change." })
  const handleOf = (accountId: string) => accountLabel(connectors.find((c) => c.id === accountId) ?? null)
  const flush = async () => (editorRef.current ? editorRef.current.flush() : true)
  /** Shows a tab (an account's id, or `SHARED_VERSION`) once the one left is saved: false when that save failed. */
  const selectVersion = async (target: string): Promise<boolean> => {
    if (target === (accountTab?.accountId ?? SHARED_VERSION)) return true
    if (switchingRef.current) return false
    switchingRef.current = true
    setSwitching(true)
    try {
      if (editable && beforeLeaveEditable && !(await beforeLeaveEditable())) return false
      if (!(await flush())) return false
      setActiveId(target)
      setPartsOpen(null)
      setTyped(null)
      return true
    } finally {
      switchingRef.current = false
      setSwitching(false)
    }
  }
  const dropCustomizing = (accountId: string) => setCustomizing((previous) => {
    const next = new Set(previous)
    next.delete(accountId)
    return next
  })
  const dropHeld = (accountId: string) => setHeld((previous) => {
    const next = new Set(previous)
    next.delete(accountId)
    return next
  })
  /** "Edit only for @handle": this account gets its own copy of the shared text to change. */
  const customizeFor = (accountId: string) => {
    setCustomizing((previous) => new Set(previous).add(accountId))
    setBases((previous) => ({ ...previous, [accountId]: sharedKey }))
  }
  /** "Use shared text again" (and the stale line's "Update"): the account's own version goes. */
  const revertToShared = async (accountId: string) => {
    // A version already sent keeps the text it went out with (All's Update wiped one).
    if (outFor(accountId)) return
    // What is typed on it goes too: a save of it under way lands first, never after the revert.
    const open = accountId === accountTab?.accountId
    const wrote = open && editorRef.current ? await editorRef.current.discard()
      : open && bodyEditing ? await (discardBody?.() ?? false) : false
    dropCustomizing(accountId)
    dropHeld(accountId)
    setPartsOpen(null)
    setTyped(null)
    setBases((previous) => Object.fromEntries(Object.entries(previous).filter(([id]) => id !== accountId)))
    if (wrote || savedCustom(accountId) || ownParts(accountId)) await onUseShared?.(accountId)
  }
  const revertAll = async (ids: string[]) => {
    for (const id of ids) await revertToShared(id)
  }
  /** "Keep mine": this version stays as it is. */
  const keepVersion = (accountId: string) => setBases((previous) => ({ ...previous, [accountId]: settled.sharedKey }))
  // On All: the accounts whose own text this shared text no longer reaches.
  const staleOthers = shared ? versions.filter((v) => stale(v.accountId) && !outFor(v.accountId)) : []
  // The accounts that go out with part 1 alone of the shared thread, the note's networks.
  const platformOf = (accountId: string) => connectors.find((c) => c.id === accountId)?.platform
  const partOneIds = versions.filter((v) => takesPartOneOnly(sharedParts.length, custom(v.accountId), platformOf(v.accountId)))
    .map((v) => v.accountId)

  const banner = (
    <div className="flex flex-col gap-1.5" onClick={(event) => event.stopPropagation()} data-testid="session-post-versions">
      {/* The shown tab's count is the card's footer's alone (never twice). */}
      <div className="flex items-center gap-2">
        <NetworkVersionTabs
          versions={versions} accounts={connectors} activeAccountId={accountTab?.accountId ?? SHARED_VERSION}
          sharedId={SHARED_VERSION} onActiveChange={(target) => void selectVersion(target)}
        />
      </div>
      {out ? (
        <p className="text-xs text-muted-foreground">
          {shared ? sharedOutLabel : versionOutLabel}
        </p>
      ) : accountTab && (
        // The composer's note on a channel's tab (`ComposerVersionTabs`).
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs text-muted-foreground" data-testid="session-post-version-note">
          {accountTab.custom ? (
            // One line: the words, then the undo as an icon (no pencil, no second row).
            <span className="inline-flex items-center gap-1 font-medium text-ink">
              {formatMessage({ id: "composer.versions.custom_for", defaultMessage: "Custom text for {handle}" }, { handle })}
              {canEdit && (
                <Hint content={useSharedLabel}>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    onClick={() => void revertToShared(accountTab.accountId)}
                    aria-label={useSharedLabel}
                    data-testid="session-post-version-use-shared"
                    className="size-6 text-muted-foreground hover:text-foreground"
                  >
                    <RotateCcw className="size-3.5" aria-hidden="true" />
                  </Button>
                </Hint>
              )}
            </span>
          ) : (
            // The same: the words, then the pencil as an icon.
            <span className="inline-flex items-center gap-1">
              {formatMessage({ id: "composer.versions.uses_shared", defaultMessage: "{handle} gets the text from All channels." }, { handle })}
              {canEdit && (
                <Hint content={editOnlyLabel}>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    onClick={() => customizeFor(accountTab.accountId)}
                    aria-label={editOnlyLabel}
                    data-testid="session-post-version-customize"
                    className="size-6 text-muted-foreground hover:text-foreground"
                  >
                    <PenLine className="size-3.5" aria-hidden="true" />
                  </Button>
                </Hint>
              )}
            </span>
          )}
        </div>
      )}
      {accountTab && partOneIds.includes(accountTab.accountId) && <OnePartNote platforms={[platformOf(accountTab.accountId)]} />}
      {shared && partOneIds.length > 0 && <OnePartNote shared platforms={partOneIds.map(platformOf)} />}
      {!out && accountTab && stale(accountTab.accountId) && (
        <StaleVersionLine
          testId="session-post-version-stale"
          text={formatMessage({ id: "composer.versions.stale", defaultMessage: "The shared text changed since you customised this one." })}
          onUpdate={() => void revertAll([accountTab.accountId])}
          onKeep={() => keepVersion(accountTab.accountId)}
        />
      )}
      {!out && staleOthers.length > 0 && (
        <StaleVersionLine
          testId="session-post-version-stale-all"
          onUpdate={() => void revertAll(staleOthers.map((v) => v.accountId))}
          onKeep={() => staleOthers.forEach((v) => keepVersion(v.accountId))}
          text={formatMessage(
          {
            id: "composer.versions.stale_others",
            defaultMessage: "{handles} {count, plural, one {keeps its own text} other {keep their own text}}, so this change isn't there.",
          },
          {
            count: staleOthers.length,
            handles: (
              <span key="handles">
                {staleOthers.map((v, index) => (
                  <span key={v.accountId}>
                    {index > 0 && ", "}
                    <button type="button" onClick={() => void selectVersion(v.accountId)} className="cursor-pointer font-medium text-ink underline-offset-2 hover:underline">
                      {handleOf(v.accountId)}
                    </button>
                  </span>
                ))}
              </span>
            ),
          },
          )}
        />
      )}
    </div>
  )
  const activeAccountId = accountTab?.accountId
  const base = {
    banner, count: versions.length, select: selectVersion, switching, shared, flush, activeAccountId,
    ownVersionIds: versions.filter((v) => v.custom).map((v) => v.accountId),
  }
  const mediaOf = (index: number) => partMedia?.[index] ?? []
  // All, or an account's own one-post version: the card's own body edits it (an own one saved as that account's).
  if (shared && editable) return base
  if (bodyEditing) {
    /** The "+": its parts from here, this account's alone (its text saved first). */
    const addPart = async () => {
      if (beforeLeaveEditable && !(await beforeLeaveEditable())) return
      setPartsOpen({ accountId: accountTab.accountId, seed: [bodyText?.() ?? shownParts[0], ""] })
    }
    return { ...base, editingAccountId: accountTab.accountId, addPart: () => void addPart() }
  }
  if (ownEditable && connector) {
    const accountId = accountTab.accountId
    const typedParts = typed?.accountId === accountId ? typed.parts : opened?.seed ?? shownParts
    const slot = (
      <SessionVersionEditor
        // One editor per account: a tab switch starts the next account's from its own text, never
        // carrying the last one's typed buffer into it (X's text saved for Threads).
        key={accountId}
        account={connector}
        platform={connector.platform}
        parts={shownParts}
        seed={opened?.seed}
        media={mediaOf}
        mediaCap={mediaCap}
        locked={locked || !onSaveParts}
        switching={switching}
        onSave={async (parts, options) => {
          setPartsOpen((previous) => previous ?? { accountId })
          // Saved as the shared words, the server keeps no version: the tab stays the account's own.
          const asShared = sameParts(parts, sharedParts)
          setCustomizing((previous) => new Set(previous).add(accountId))
          if (asShared) setHeld((previous) => new Set(previous).add(accountId))
          const ok = onSaveParts ? await onSaveParts(accountId, parts, options) : false
          if (ok !== asShared) dropHeld(accountId)
          return ok
        }}
        onLive={(parts) => setTyped({ accountId, parts })}
        handleRef={editorRef}
      />
    )
    const live = { accountId, parts: writtenParts(typedParts) }
    const own = {
      ...base, connector, slot, live, mediaInSlot: true,
      // Copy reads what is typed now, not the last save.
      liveText: () => (editorRef.current?.read() ?? live.parts).join("\n\n"),
      addPart: () => editorRef.current?.addPart(),
      addPartReason: typedParts.length >= MAX_VERSION_PARTS
        ? formatMessage({ id: "composer.validation.max_parts", defaultMessage: "Multipart posts support up to 25 parts" }) : null,
    }
    // One own post is no thread: no "Thread · 1 part" badge, its text counted as one post's.
    return typedParts.length === 1 ? { ...own, content: typedParts[0] } : { ...own, meta: partsMeta(typedParts) }
  }
  // Read-only: the footer's "+" never changes the shared thread from here.
  const addPartReason = out
    ? shared ? sharedOutLabel : versionOutLabel
    : formatMessage({ id: "composer.versions.uses_shared", defaultMessage: "{handle} gets the text from All channels." }, { handle })
  // One post on a thread card: its text, and part 1's media for the card to show (its own gallery is the thread's).
  if (shownParts.length === 1) return { ...base, out, connector, addPartReason, content: shownParts[0], media: mediaOf(0) }

  const slot = (
    // Drawn as All draws its thread (each part under its account, "2/4"): a bare list read as one merged post.
    <div translate="no" className="notranslate" data-testid="session-post-version-text">
      <ThreadPreview
        key={accountTab?.accountId}
        parts={shownParts.map((content, index) => ({ content, media: mediaOf(index) }))}
        platform={connector?.platform ?? post.contentPlatform}
        userName={connector?.platform_username}
        userAvatarUrl={connector?.platform_avatar_url}
        verifiedType={connector?.verified_type}
        firstPartInCardHeader
        firstPartIdentity
        alwaysExpanded
      />
    </div>
  )
  return { ...base, out, connector, addPartReason, slot, mediaInSlot: true, meta: partsMeta(shownParts), liveText: () => shownParts.join("\n\n") }
}
