import type { IntlShape } from "react-intl"
import { accountIssueMessage, composerIssues, type ComposerIssue } from "@/components/post/composerIssues"
import { blankRootAllowed, blankRootCopyIds, partOverLimitMessage } from "@/components/post/composerTextIssue"
import { audioRulesError, mediaRequiredError, threadsVideoSpecError, tiktokVideoSpecError } from "@/components/post/postMediaCompatibility"
import { settingsValues } from "@/components/post/ComposerNetworkSettings"
import type { ComposerPlatformSettings } from "@/components/post/useComposerPlatformSettings"
import { accountPublishCharLimit } from "@/components/post/sessionPostLimits"
import { postTypeFor, settingsSchema } from "@/lib/networkLimits"
import { settingIssue, type SettingsContext } from "@/components/post/networkSettingsSchema"
import { postLength } from "@/lib/postLength"
import type { ConnectorResponse } from "@/types/connector"
import type { PartInput, PostMedia } from "@/types/post"

/** Where a row of the chat card's issues sends the user. */
export type SessionPostIssueFix =
  /** The text: an account's own version, or the shared one ("All": null). */
  | { kind: "text"; accountId: string | null; /** The part (1-based) the issue is about, when one. */ part?: number }
  /** The account's settings strip, opened. */
  | { kind: "settings"; accountId: string }
  /** The media button. */
  | { kind: "media"; accountId: string }
  /** The account's tab; its row offers the reconnect. */
  | { kind: "reconnect"; accountId: string }
  /** The account picker: no channel ticked. */
  | { kind: "accounts" }

export interface SessionPostIssue extends Pick<ComposerIssue, "key" | "message" | "reconnect"> {
  /** The account it holds back; none for "no channel". */
  accountId: string | null
  fix: SessionPostIssueFix
}

export interface SessionPostIssuesInput {
  intl: Pick<IntlShape, "formatMessage" | "formatList" | "locale">
  /** The ticked accounts the card could still send to. */
  connectors: ConnectorResponse[]
  /** Each account's text as it would go out, part by part (`sessionPostLimits.targetTexts`). */
  textsFor: (connector: ConnectorResponse) => string[]
  /** The shared text's parts, and each account's own (one post: its text), as shown now. */
  sharedParts: string[]
  partsOverrides: Record<string, string[]>
  contentOverrides: Record<string, string>
  /** Each account's saved settings. */
  settingsFor: (connectorId: string) => ComposerPlatformSettings
  /** What an account's settings depend on (several parts there, media). */
  settingsContextFor: (connector: ConnectorResponse) => SettingsContext
  /** Part 1's media. */
  media: { images: number; videos: number }
  /** Part 1's attachments, a video's facts (length, width, frame rate) with them: the network's video limits. */
  mediaItems?: PostMedia[]
}

/**
 * Every reason the chat card can't go out, as the composer's footer lists them
 * (`composerIssues`, its words and its "{network} {handle}: …" rows): a version
 * past what its account accepts, a channel that needs a reconnect, a setting
 * the network needs, media the network needs, or no channel at all. Each row
 * names the fix it leads to. The server's preflight still has the last word.
 */
export function sessionPostIssues(input: SessionPostIssuesInput): SessionPostIssue[] {
  const { intl, connectors } = input
  if (connectors.length === 0) {
    return [{
      key: "accounts:none",
      message: intl.formatMessage({ id: "studio.work.pick_account", defaultMessage: "Pick a channel" }),
      accountId: null,
      fix: { kind: "accounts" },
    }]
  }
  const byId = new Map(connectors.map((connector) => [connector.id, connector]))

  // A version's text past its account's limit: the composer's own row for it.
  const textErrors: Record<string, string> = {}
  const textParts: Record<string, number> = {}
  for (const connector of connectors) {
    const limit = accountPublishCharLimit(connector)
    const index = input.textsFor(connector).findIndex((text) => postLength(connector.platform, text) > limit)
    if (index < 0) continue
    textErrors[connector.id] = partOverLimitMessage(intl, connector, index + 1, limit)
    textParts[connector.id] = index + 1
  }
  const ids = new Set(connectors.map((connector) => connector.id))
  const none = new Set<string>()
  const asParts = (texts: string[]): PartInput[] => texts.map((content) => ({ content, mediaIds: [] }))
  const partsOverrides = Object.fromEntries(Object.entries(input.partsOverrides).map(([id, texts]) => [id, asParts(texts)]))
  const own = (id: string) => input.partsOverrides[id] !== undefined || input.contentOverrides[id] !== undefined
  const built = composerIssues({
    intl, connectors,
    canonicalParts: asParts(input.sharedParts),
    partsOverrides,
    contentOverrides: input.contentOverrides,
    // Media with no words (Instagram, Facebook): part 1 may be blank there, as at send.
    blankRootCopies: blankRootCopyIds(
      [...ids], asParts(input.sharedParts), partsOverrides, input.contentOverrides,
      (id) => blankRootAllowed(byId.get(id)?.platform, input.media.images + input.media.videos > 0, false),
    ),
    publishIds: ids, publishErrors: textErrors, publishParts: textParts,
    scheduleIds: none, scheduleErrors: {}, scheduleParts: {}, schedules: {}, existingRows: {},
    modeFor: () => "auto", conflictingRows: 0,
  })
  const issues: SessionPostIssue[] = []
  for (const issue of built) {
    // "shared:empty" is about the shared text; every other row about one account ("target:{id}", "reconnect:{id}", "empty:{id}").
    if (issue.key === "shared:empty") {
      issues.push({ key: issue.key, message: issue.message, accountId: null, fix: { kind: "text", accountId: null, part: partOf(issue) } })
      continue
    }
    const accountId = issue.key.slice(issue.key.indexOf(":") + 1)
    if (!byId.has(accountId)) continue
    issues.push(issue.reconnect
      ? { key: issue.key, message: issue.message, reconnect: true, accountId, fix: { kind: "reconnect", accountId } }
      : { key: issue.key, message: issue.message, accountId, fix: { kind: "text", accountId: own(accountId) ? accountId : null, part: partOf(issue) } })
  }

  // What the network itself needs: a setting with no default, then media (the composer's
  // catalog check, `networkRequirementIssue`).
  for (const connector of connectors) {
    const values = settingsValues(input.settingsFor(connector.id))
    const setting = settingIssue(intl, connector.platform, settingsSchema(connector.platform), values, input.settingsContextFor(connector))
    if (setting) {
      issues.push({ key: `setting:${connector.id}`, message: accountIssueMessage(intl, connector, setting), accountId: connector.id, fix: { kind: "settings", accountId: connector.id } })
    }
    const { images, videos } = input.media
    // An audio file where the network takes none, or beside other files, as the composer blocks it.
    const audios = (input.mediaItems ?? []).filter((item) => item.mediaType === "audio" && item.status !== "removed")
      .map((item) => ({ mimeType: item.mimeType, fileSize: item.fileSize }))
    const audioError = audioRulesError(intl, connector, { images, videos, gifs: 0, audios })
    if (audioError) {
      issues.push({ key: `media:${connector.id}`, message: accountIssueMessage(intl, connector, audioError), accountId: connector.id, fix: { kind: "media", accountId: connector.id } })
      continue
    }
    const type = postTypeFor(connector, values.post_type, images + videos)
    const needsMedia = mediaRequiredError(intl, connector.platform, { ...input.media, gifs: 0 }, type)
    if (needsMedia) {
      issues.push({ key: `media:${connector.id}`, message: accountIssueMessage(intl, connector, needsMedia), accountId: connector.id, fix: { kind: "media", accountId: connector.id } })
    }
    // A video the network refuses (Threads over 5 minutes, TikTok's frame rate), as the composer blocks it
    // (`useComposerValidation`): the card's Queue waits too, never the publish's refusal.
    const videoError = connector.platform === "threads" ? threadsVideoSpecError(intl, input.mediaItems ?? [])
      : connector.platform === "tiktok" ? tiktokVideoSpecError(intl, input.mediaItems ?? []) : null
    if (videoError) {
      issues.push({ key: `video:${connector.id}`, message: accountIssueMessage(intl, connector, videoError), accountId: connector.id, fix: { kind: "media", accountId: connector.id } })
    }
  }
  return issues
}

/**
 * Puts the user on an issue's field inside the chat card `card`, once its tab
 * shows (looked up a frame later, as `focusIssue` does in the composer): the
 * text (one post: its network preview opens the editor), the settings strip's
 * header, the media button, the account picker (opened), or the account's tab.
 */
/** The part a composer issue points at (its `focus`), when one. */
function partOf(issue: { focus?: { kind: string; part?: number } | null }): number | undefined {
  // Part 1 is where the text starts anyway: only a later part is named.
  return issue.focus?.kind === "part" && issue.focus.part && issue.focus.part > 1 ? issue.focus.part : undefined
}

export function focusCardField(card: HTMLElement | null, kind: SessionPostIssueFix["kind"], part?: number) {
  if (!card) return
  const find = (): HTMLElement | null => {
    const one = (selector: string) => card.querySelector<HTMLElement>(selector)
    if (kind === "text") {
      // A thread's part N ("Part 2 needs text" put the cursor in part 1).
      if (part && part > 1) {
        const nth = (selector: string) => card.querySelectorAll<HTMLElement>(selector)[part - 1] ?? null
        const field = nth('[data-testid="thread-part"] textarea')
        if (field) return field
      }
      return one('textarea[data-testid="session-post-body"]')
        ?? one('[data-testid="thread-part"] textarea') ?? one('[data-testid="network-post-card"][role="button"]')
    }
    if (kind === "settings") return one('[data-testid="session-post-settings"] button')
    if (kind === "media") return one('[data-testid="composer-media-menu"]') ?? one('[data-testid="composer-media-upload"]')
    if (kind === "accounts") return one('[data-testid="session-account-picker"]')
    return one('[role="tab"][aria-selected="true"]')
  }
  let frames = 0
  const attempt = () => {
    const element = find()
    if (!element) {
      if (++frames < 30) requestAnimationFrame(attempt)
      return
    }
    element.scrollIntoView({ block: "center", behavior: "smooth" })
    // A preview opens its editor on a click (the editor takes the focus), the picker its list.
    if (element.matches('[data-testid="network-post-card"], [data-testid="session-account-picker"]')) {
      element.click()
      // A collapsed thread's part N: once its editor shows, the cursor goes there.
      if (kind === "text" && part && part > 1) {
        let waits = 0
        const toPart = () => {
          const field = card.querySelectorAll<HTMLElement>('[data-testid="thread-part"] textarea')[part - 1]
          if (field) field.focus()
          else if (++waits < 30) requestAnimationFrame(toPart)
        }
        requestAnimationFrame(toPart)
      }
    } else element.focus({ preventScroll: true })
  }
  requestAnimationFrame(() => requestAnimationFrame(attempt))
}
