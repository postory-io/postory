import type { IntlShape } from "react-intl"
import { platformLabel } from "@/components/post/scheduleRowInsight"
import { isScheduleWrite, isSettledDelivery, isSkippedLocalTime, scheduleToIso } from "@/components/post/composerScheduleDiff"
import { requiresReconnectForAutoPublish } from "@/components/post/scheduleAccountAvailability"
import { accountPostLength, accountPublishCharLimit } from "@/components/post/sessionPostLimits"
import type { AccountSchedule } from "@/components/post/accountSchedule"
import type { ConnectorResponse } from "@/types/connector"
import type { PartInput } from "@/types/post"
import type { ScheduledPost, ScheduledPostMode } from "@/types/scheduled-post"
import { accountCapabilityState, repeatRefusal, takesCapability } from "@/lib/capabilities"
import { accountLabel } from "@/lib/platformNames"
import { firstRepeatCopyAt, type RepeatChoice } from "@/services/postRepeat"

/** Where a click on an issue sends the user: a version's part, a first comment, the time, or a channel. */
export type IssueFocus =
  | { kind: "part"; target: "shared" | string; part: number }
  | { kind: "comment"; target: "shared" | string }
  | { kind: "time"; connectionId?: string }
  | { kind: "channel"; connectionId: string }
  /** The channel's own settings (a board, a server's channel, a post type), on its tab. */
  | { kind: "settings"; connectionId: string }
  /** The media menu of the copy the channel takes. */
  | { kind: "media"; target: "shared" | string }
  | { kind: "plug" }
  | { kind: "repeat" }

/** One reason the post can't go out as planned, shown in the footer's issues list. */
export interface ComposerIssue {
  key: string
  message: string
  focus: IssueFocus
  /** A channel that needs a reconnect: the row offers it (in a new tab). */
  reconnect?: boolean
  /** A fix the row offers in one click: a link out of X's main post into a reply. */
  action?: "move_link"
}

export interface ComposerIssuesInput {
  intl: Pick<IntlShape, "formatMessage" | "locale">
  connectors: ConnectorResponse[]
  canonicalParts: PartInput[]
  partsOverrides: Record<string, PartInput[]>
  contentOverrides: Record<string, string>
  publishIds: ReadonlySet<string>
  publishErrors: Record<string, string>
  publishParts: Record<string, number>
  /** Each error's code: a fix of one click (`x_link_in_main`), or where it is made (`network_setting`, `network_media`). */
  publishCodes?: Record<string, string>
  scheduleIds: ReadonlySet<string>
  scheduleErrors: Record<string, string>
  scheduleParts: Record<string, number>
  scheduleCodes?: Record<string, string>
  schedules: Record<string, AccountSchedule>
  existingRows: Record<string, ScheduledPost>
  modeFor: (connectionId: string) => ScheduledPostMode
  conflictingRows: number
  /** The post's first comment and each account's own (`""` = none there). */
  firstComment?: string
  commentOverrides?: Record<string, string>
  /** The copies ("shared" or an account's id) whose part 1 may be blank: media
   *  without words on Instagram or Facebook (`blankRootAllowed`), or a shared
   *  copy no destination inherits. */
  blankRootCopies?: ReadonlySet<string>
  /** The Auto-plug's reply, counted against each account that takes it. */
  autoPlugReply?: string
  /** The repeat a post with no time yet starts with once its schedule saves: the one chosen here, or the one it still holds. */
  pendingRepeat?: RepeatChoice | null
  now?: Date
}

/** An issue about one account: "X @handle: {reason}". */
export function accountIssueMessage(
  intl: Pick<IntlShape, "formatMessage">,
  connector: Pick<ConnectorResponse, "platform" | "platform_username" | "platform_display_name">,
  reason: string,
): string {
  return intl.formatMessage(
    { id: "composer.blocker.account", defaultMessage: "{network} {handle}: {reason}" },
    // A Discord server or a private Telegram chat has no handle: its name says which one.
    { network: platformLabel(connector.platform), handle: connector.platform_username || connector.platform_display_name ? accountLabel(connector) : "", reason },
  )
}

const filled = (parts: PartInput[]) => parts.some((part) => part.content.trim())

/**
 * Every current reason the post can't go out as planned, each naming the
 * network and account (or the shared text) it is about, in the channel row's
 * order: a version's text or media, a channel that needs a reconnect to
 * auto-publish, an empty part, a first comment over an account's limit, a
 * missing or past time, rows in conflict.
 * Nothing while the editor is empty: an empty editor says it alone. The
 * server's preflight still has the last word.
 */
export function composerIssues(input: ComposerIssuesInput): ComposerIssue[] {
  const { intl, connectors, canonicalParts, partsOverrides, contentOverrides, existingRows } = input
  const blankRoot = input.blankRootCopies ?? new Set<string>()
  if (!filled(canonicalParts) && !Object.values(partsOverrides).some(filled)
    && !Object.values(contentOverrides).some((text) => text.trim()) && blankRoot.size === 0) return []

  const issues: ComposerIssue[] = []
  const ownCopy = (id: string) => partsOverrides[id] !== undefined || contentOverrides[id] !== undefined
  const account = (connector: ConnectorResponse, reason: string) => accountIssueMessage(intl, connector, reason)
  const live = (id: string) => {
    const row = existingRows[id]
    return !row || !isSettledDelivery(row.status)
  }

  // A copy's first empty part (1-based), 0 when none: said once below for the
  // shared text ("All channels: …") and once for each account's own parts.
  // A copy whose part 1 may be blank counts from part 2.
  const firstEmpty = (copy: PartInput[] | undefined, target: string) => (copy
    ? copy.findIndex((part, index) => !part.content.trim() && !(index === 0 && blankRoot.has(target))) + 1
    : 0)
  const sharedEmptyPart = firstEmpty(canonicalParts, "shared")

  // A version's own problem (text over a limit, media the network refuses).
  for (const connector of connectors) {
    const scheduled = input.scheduleIds.has(connector.id)
    const reason = scheduled
      ? input.scheduleErrors[connector.id]
      : input.publishIds.has(connector.id) ? input.publishErrors[connector.id] : undefined
    if (!reason) continue
    const part = (scheduled ? input.scheduleParts : input.publishParts)[connector.id]
    const code = (scheduled ? input.scheduleCodes : input.publishCodes)?.[connector.id]
    if (code === "x_link_in_main") continue
    // The account's text check stops at the first failing part, so a failure on
    // its copy's first empty part is that empty part: the empty-part lines below
    // say it — once for the shared text, not again for each account on it.
    const emptyPart = ownCopy(connector.id) ? firstEmpty(partsOverrides[connector.id], connector.id) : sharedEmptyPart
    if (emptyPart > 0 && part === emptyPart) continue
    issues.push({
      key: `target:${connector.id}`,
      message: account(connector, reason),
      focus: part
        ? { kind: "part", target: ownCopy(connector.id) ? connector.id : "shared", part }
        : code === "network_setting"
          ? { kind: "settings", connectionId: connector.id }
          : code === "network_media"
            ? { kind: "media", target: (partsOverrides[connector.id]?.length ?? 0) > 1 ? connector.id : "shared" }
            : { kind: "channel", connectionId: connector.id },
    })
  }

  // Auto-publish needs a working connection; a reminder doesn't.
  for (const connector of connectors) {
    const selected = input.scheduleIds.has(connector.id) || input.publishIds.has(connector.id)
    if (!selected || !live(connector.id) || !requiresReconnectForAutoPublish(connector)) continue
    if (input.scheduleIds.has(connector.id) && input.modeFor(connector.id) === "reminder") continue
    // A delivery the save leaves as it is (same time, same mode) is not this
    // edit's to block: the other channels still save.
    const row = existingRows[connector.id]
    if (row && !input.publishIds.has(connector.id) && input.modeFor(connector.id) === row.mode
      && !isScheduleWrite(row, scheduleToIso(input.schedules[connector.id]))) continue
    issues.push({
      key: `reconnect:${connector.id}`,
      message: account(connector, intl.formatMessage({ id: "composer.issues.reconnect", defaultMessage: "Reconnect to auto-publish (a reminder still works)" })),
      focus: { kind: "channel", connectionId: connector.id },
      reconnect: true,
    })
  }

  if (sharedEmptyPart > 0) {
    const reason = intl.formatMessage({ id: "composer.validation.part_needs_text", defaultMessage: "Part {part} needs text" }, { part: sharedEmptyPart })
    issues.push({
      key: "shared:empty",
      message: intl.formatMessage({ id: "composer.blocker.original", defaultMessage: "All channels: {reason}" }, { reason }),
      focus: { kind: "part", target: "shared", part: sharedEmptyPart },
    })
  }
  for (const connector of connectors) {
    const part = firstEmpty(partsOverrides[connector.id], connector.id)
    if (part === 0) continue
    const reason = intl.formatMessage({ id: "composer.validation.part_needs_text", defaultMessage: "Part {part} needs text" }, { part })
    issues.push({ key: `empty:${connector.id}`, message: account(connector, reason), focus: { kind: "part", target: connector.id, part } })
  }

  // A first comment is counted against each account it goes to, as that
  // network counts (the save's own check: `posts/comment.py`).
  for (const connector of connectors) {
    if (!input.scheduleIds.has(connector.id) && !input.publishIds.has(connector.id)) continue
    const own = input.commentOverrides?.[connector.id]
    if (own === undefined && !takesCapability(accountCapabilityState(connector, "first_comment"))) continue
    const text = (own ?? input.firstComment ?? "").trim()
    if (!text) continue
    const limit = accountPublishCharLimit(connector)
    const count = accountPostLength(connector, text)
    if (count <= limit) continue
    issues.push({
      key: `comment:${connector.id}`,
      message: account(connector, intl.formatMessage(
        { id: "composer.issues.comment_too_long", defaultMessage: "First comment is {count} / {limit} characters" },
        { count, limit },
      )),
      focus: { kind: "comment", target: own !== undefined ? connector.id : "shared" },
    })
  }

  // The Auto-plug's reply goes out as a post of its own: each account that
  // takes it refuses it past its limit, as it refuses the post.
  const plugReply = input.autoPlugReply?.trim() ?? ""
  for (const connector of plugReply ? connectors : []) {
    if (!input.scheduleIds.has(connector.id) && !input.publishIds.has(connector.id)) continue
    if (!takesCapability(accountCapabilityState(connector, "auto_plug_reply"))) continue
    const limit = accountPublishCharLimit(connector)
    const count = accountPostLength(connector, plugReply)
    if (count <= limit) continue
    issues.push({
      key: `plug:${connector.id}`,
      message: account(connector, intl.formatMessage(
        { id: "composer.issues.plug_too_long", defaultMessage: "Auto-plug reply is {count} / {limit} characters" },
        { count, limit },
      )),
      focus: { kind: "plug" },
    })
  }

  const now = input.now ?? new Date()
  for (const connector of connectors) {
    if (!input.scheduleIds.has(connector.id)) continue
    const iso = scheduleToIso(input.schedules[connector.id])
    const reason = !iso
      ? intl.formatMessage({ id: "composer.blocker.pick_time", defaultMessage: "Pick a date and time" })
      : isScheduleWrite(existingRows[connector.id], iso) && new Date(iso) <= now
        ? intl.formatMessage({ id: "composer.blocker.pick_future", defaultMessage: "Pick a time in the future" })
        : isSkippedLocalTime(input.schedules[connector.id])
          ? intl.formatMessage(
            { id: "composer.blocker.skipped_time", defaultMessage: "This time doesn't exist on {date} — clocks move forward. Pick another time." },
            { date: skippedDay(intl, input.schedules[connector.id].date) },
          )
          : null
    if (reason) issues.push({ key: `time:${connector.id}`, message: account(connector, reason), focus: { kind: "time", connectionId: connector.id } })
  }

  // A repeat set before the post has a time is saved after its deliveries: an
  // end before the first copy would leave them made and the repeat refused.
  const repeat = input.pendingRepeat
  const refused = repeat && repeatRefusal(
    connectors.filter((connector) => input.scheduleIds.has(connector.id)).map((connector) => connector.platform), intl.locale)
  if (refused) {
    issues.push({
      key: "repeat:network",
      message: intl.formatMessage(
        { id: "composer.repeat.refused", defaultMessage: "{reason}. Turn the repeat off, or take that channel off this post." },
        { reason: refused },
      ),
      focus: { kind: "repeat" },
    })
  }
  if (repeat?.until) {
    const times = connectors.filter((connector) => input.scheduleIds.has(connector.id))
      .map((connector) => scheduleToIso(input.schedules[connector.id])).filter((iso): iso is string => !!iso)
    const anchor = times.length ? times.reduce((a, b) => (new Date(a) <= new Date(b) ? a : b)) : null
    const first = firstRepeatCopyAt(anchor, repeat.interval)
    if (first && first > new Date(repeat.until)) {
      issues.push({
        key: "repeat:until",
        message: intl.formatMessage(
          { id: "composer.repeat.until_before_first", defaultMessage: "The first copy goes out on {date}, after this end date. Choose a later end date." },
          { date: first.toLocaleDateString(intl.locale, { month: "short", day: "numeric" }) },
        ),
        focus: { kind: "repeat" },
      })
    }
  }

  if (input.conflictingRows > 0) {
    issues.push({
      key: "conflicts",
      message: intl.formatMessage({ id: "composer.issues.conflicts", defaultMessage: "Some channels have more than one active delivery — resolve them under the date" }),
      focus: { kind: "time" },
    })
  }
  return issues
}

/** A schedule's `yyyy-MM-dd` as "Mar 29". */
function skippedDay(intl: Pick<IntlShape, "locale">, day: string): string {
  const [y, m, d] = day.split("-").map(Number)
  return new Date(y, m - 1, d).toLocaleDateString(intl.locale, { month: "short", day: "numeric" })
}

/**
 * Sends the user to an issue's cause: its version's tab, then the part's
 * editor (the thread editor remounts on a tab change, so it is looked up a
 * frame later); the date popover and the channel's time; the channel's
 * settings, opened on its tab; the media menu, opened; or the channel.
 */
export function focusIssue(
  focus: IssueFocus,
  actions: {
    activeCopyTarget: string
    setActiveCopyTarget: (target: string) => void
    setSharedCopyPinned: (pinned: boolean) => void
    openWhen: () => void
    /** A phone showing Preview: switch to the editor, where the field is. */
    showEditor?: () => void
  },
) {
  if (focus.kind !== "time") actions.showEditor?.()
  // The tab the fix is on: a copy's, or the channel's, where its settings show.
  const tab = focus.kind === "part" || focus.kind === "comment" || focus.kind === "media" ? focus.target
    : focus.kind === "settings" ? focus.connectionId : null
  if (tab !== null) {
    if (tab !== actions.activeCopyTarget) {
      actions.setSharedCopyPinned(tab === "shared")
      actions.setActiveCopyTarget(tab)
    }
  } else if (focus.kind === "time") {
    actions.openWhen()
  }
  const find = () => {
    if (focus.kind === "time") {
      const popover = document.querySelector<HTMLElement>('[data-testid="composer-when-popover"]')
      if (!popover) return null
      return (focus.connectionId
        ? popover.querySelector<HTMLElement>(`[data-schedule-row="${CSS.escape(focus.connectionId)}"] input[type="time"]`)
        : null) ?? popover.querySelector<HTMLElement>('input[type="time"]')
    }
    const modal = document.querySelector<HTMLElement>('[data-testid="composer-modal"]')
    if (!modal) return null
    // The editor is still hidden behind a phone's Preview: wait for the switch.
    if (modal.querySelector('[data-composer-pane="editor"][data-phone-hidden]')) return null
    if (focus.kind === "channel") {
      return modal.querySelector<HTMLElement>(`[data-channel-id="${CSS.escape(focus.connectionId)}"]`)
    }
    if (focus.kind === "settings") {
      // The field it lacks (else its first), once the block, mounted with the channel's tab, is open.
      const panel = modal.querySelector<HTMLElement>(`[data-testid="network-settings-panel"][data-connection-id="${CSS.escape(focus.connectionId)}"]`)
      const missing = panel?.dataset.missingField
      return (missing ? panel?.querySelector<HTMLElement>(`[data-field="${CSS.escape(missing)}"] :is(button, input, textarea)`) : null)
        ?? panel?.querySelector<HTMLElement>('[data-field] :is(button, input, textarea)') ?? null
    }
    if (focus.kind === "media") {
      const menu = modal.querySelector<HTMLButtonElement>('[data-testid="composer-media-menu"]')
      return menu && !menu.disabled ? menu : null
    }
    if (focus.kind === "plug") return modal.querySelector<HTMLElement>('[data-testid="auto-plug-reply"]')
    if (focus.kind === "repeat") return modal.querySelector<HTMLElement>('[data-testid="composer-repeat-trigger"]')
    if (focus.kind === "comment") {
      // An account's own comment sits in its tab's network settings (open, or its toggle).
      return focus.target === "shared"
        ? modal.querySelector<HTMLElement>('[data-testid="first-comment-input"]')
        : modal.querySelector<HTMLElement>('[data-testid="comment-override-input"]')
          ?? modal.querySelector<HTMLElement>('[data-testid="comment-override-toggle"]')
    }
    return modal.querySelector<HTMLElement>(`[data-testid="thread-part"][data-part-index="${focus.part - 1}"] textarea`)
      ?? modal.querySelector<HTMLElement>('[data-composer-editor="single"]')
  }
  // An account's own comment is inside its settings, closed by default: open
  // them, then wait for the field to mount (the tab may be changing too).
  const settingsOf = focus.kind === "settings" ? focus.connectionId
    : focus.kind === "comment" && focus.target !== "shared" ? focus.target : null
  let frames = 0
  const attempt = () => {
    const element = find()
    if (!element) {
      // Asked each frame until the account's settings, mounted with its tab, open.
      if (settingsOf) window.dispatchEvent(new CustomEvent(OPEN_NETWORK_SETTINGS_EVENT, { detail: settingsOf }))
      if (++frames < 30) requestAnimationFrame(attempt)
      return
    }
    element.focus({ preventScroll: true })
    element.scrollIntoView({ block: "center", behavior: "smooth" })
    // The menu opens as a key press opens it: upload, the library.
    if (focus.kind === "media") element.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }))
  }
  requestAnimationFrame(() => requestAnimationFrame(attempt))
}

/** Window event: open the network settings of the account in `detail` (an issue lives there). */
export const OPEN_NETWORK_SETTINGS_EVENT = "postory:composer-open-network-settings"
