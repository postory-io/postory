import type { IntlShape } from "react-intl"
import { countingMode } from "@/lib/postLength"
import { networkDescriptor, networksSnapshot } from "@/lib/networkLimits"
import { networkName, accountCapabilityState, capabilityReason } from "@/lib/capabilities"
import { canThread } from "@/types/post"
import { sharedTextTargets } from "@/lib/accountParts"
import type { PartInput } from "@/types/post"
import type { ConnectorResponse } from "@/types/connector"
import { accountPostLength, accountPublishCharLimit, isXFreeTierLimit } from "@/components/post/sessionPostLimits"

import { deliveryExtras, type PlanPreviewInput } from "@/lib/deliveryPlanPreview"

type ValidationIntl = Pick<IntlShape, "formatMessage">

type ValidationTarget = Pick<ConnectorResponse, "platform"> & Partial<Pick<ConnectorResponse, "text_limits">>

/** Why a post cannot go to an account, and the part (1-based) it is about —
 *  null when it is about the post as a whole (too many parts). */
export interface ComposerIssue {
  message: string
  part: number | null
  /** Set where the composer offers a one-click fix: the link moves to a reply. */
  code?: "x_link_in_main"
}

/** The networks whose post takes media with no words (a photo-only post, a
 *  story): the server's `publish_media_meta.MEDIA_WITHOUT_TEXT`. */
// This flag travels with each visible network in GET /api/networks.

/** Whether an account's part 1 may carry no text, as the server judges it
 *  (`publish_media_meta.blank_root_allowed`): an Instagram or Facebook post
 *  (not an answer to a comment) whose part 1 has uploaded media. Later parts,
 *  text-only posts and every other network still need words. */
export function blankRootAllowed(platform: string | null | undefined, partOneHasMedia: boolean, isReply: boolean): boolean {
  return networkDescriptor(platform)?.caption_optional_with_media === true && partOneHasMedia && !isReply
}

/** Check the operations that this delivery will perform with this account's grant. */
/** The copies ("shared", or an account's own parts) whose part 1 may be blank:
 *  one an account sending it takes without words (`blankOk`), and the shared
 *  one when every destination has its own copy (R2F-003: it goes nowhere). Each
 *  other account on it still names its empty part 1 in its own check. */
export function blankRootCopyIds(
  destinationIds: string[],
  sharedParts: PartInput[],
  partsOverrides: Record<string, PartInput[]>,
  contentOverrides: Record<string, string>,
  blankOk: (id: string, parts: PartInput[]) => boolean,
): Set<string> {
  const sharedCopyIds = sharedTextTargets(destinationIds, contentOverrides, partsOverrides)
  const sharedUnused = destinationIds.length > 0 && sharedCopyIds.length === 0
  return new Set<string>([
    ...(sharedUnused || sharedCopyIds.some((id) => blankOk(id, sharedParts)) ? ["shared"] : []),
    ...Object.entries(partsOverrides).filter(([id, parts]) => blankOk(id, parts)).map(([id]) => id),
  ])
}

export function deliveryPermissionIssue(
  intl: Pick<IntlShape, "formatMessage" | "locale">, account: ConnectorResponse,
  partCount: number, extras: Omit<PlanPreviewInput, "parts" | "platform">,
) {
  const operations = !extras.isGhost && partCount > 1 ? ["thread"] : []
  for (const part of deliveryExtras({ ...extras, platform: account.platform }, partCount)) {
    operations.push(part.kind === "comment" ? "first_comment" : "finisher")
  }
  for (const operation of operations) {
    const state = accountCapabilityState(account, operation)
    if (!state || state === "available") continue
    return {
      reconnect: state === "needs_reconnect",
      message: capabilityReason(operation, state, account.platform, intl.locale) ?? intl.formatMessage(
        { id: "composer.validation.multipart_unavailable", defaultMessage: "This account cannot publish multipart posts." },
      ),
    }
  }
  return null
}

/** The first reason ``parts`` cannot go to this account; each is measured against
 *  the account's own limit (`text_limits.publish_limit`: X 280 when X told us it
 *  is free, else 25,000). `blankRootOk`: part 1 may be empty (`blankRootAllowed`). */
export function multipartTextIssue(
  intl: ValidationIntl, target: ValidationTarget, parts: PartInput[], blankRootOk = false,
): ComposerIssue | null {
  const { platform } = target
  if (parts.length === 0 || parts.length > 25) {
    return { part: null, message: intl.formatMessage({ id: "composer.validation.max_parts", defaultMessage: "Multipart posts support up to 25 parts" }) }
  }
  // A network whose catalog entry takes no parts (thread_mode none: LinkedIn)
  // posts one: an own version of several parts there can never go out (without
  // one it takes part 1 alone: `resolveAccountParts`). Unknown until the
  // catalog arrives: the server judges then.
  if (parts.length > 1 && networksSnapshot() !== null && !canThread(platform)) {
    return {
      part: null,
      message: intl.formatMessage(
        { id: "composer.validation.platform_no_multipart", defaultMessage: "{platform} posts one part: give it its own version" },
        { platform: networkName(platform) },
      ),
    }
  }
  for (let index = 0; index < parts.length; index++) {
    const content = parts[index].content
    const part = index + 1
    if (!content.trim()) {
      if (index === 0 && blankRootOk) continue
      return { part, message: intl.formatMessage({ id: "composer.validation.part_needs_text", defaultMessage: "Part {part} needs text" }, { part }) }
    }
    const length = accountPostLength(target, content)
    // The account's own ceiling: X by its subscription, every other platform
    // its postCharHardLimit (Instagram 2,200, Facebook 63,206).
    const limit = accountPublishCharLimit(target)
    if (length > limit) return { part, message: partOverLimitMessage(intl, target, part, limit) }
    const maxLinks = networkDescriptor(platform)?.limits.links
    if (maxLinks != null && (content.match(/(?:https?:\/\/|www\.)\S+/gi)?.length ?? 0) > maxLinks) {
      return {
        part,
        message: intl.formatMessage(
          { id: "composer.validation.part_link_limit", defaultMessage: "{network} allows at most {limit, plural, one {# link} other {# links}} in part {part}" },
          { network: networkName(platform), limit: maxLinks, part },
        ),
      }
    }
    if (platform === "x" && (content.match(/(^|[^\w])\$[A-Za-z][A-Za-z0-9_]*/g)?.length ?? 0) > 1) {
      return { part, message: intl.formatMessage({ id: "composer.validation.x_one_cashtag", defaultMessage: "X allows one cashtag in part {part}" }, { part }) }
    }
  }
  // YouTube refuses these in a description (`invalidDescription`); the server's preflight says the same
  // (`publish_media_youtube`), here before Schedule.
  if (platform === "youtube" && /[<>]/.test(parts[0].content)) {
    return { part: 1, message: intl.formatMessage({ id: "composer.validation.youtube_description_angle_brackets", defaultMessage: "A YouTube description can't contain < or >." }) }
  }

  return null
}

/** "Part 2 exceeds the 280 character limit…": a part past what this account
 *  accepts (`accountPublishCharLimit`), in the network's own units. */
export function partOverLimitMessage(intl: ValidationIntl, target: ValidationTarget, part: number, limit: number): string {
  if (isXFreeTierLimit(target, limit)) {
    return intl.formatMessage(
      { id: "composer.validation.part_over_x_free_limit", defaultMessage: "Part {part} exceeds the {limit} character limit of an X account without Premium" },
      { part, limit },
    )
  }
  return ["graphemes", "mastodon_weighted"].includes(countingMode(target.platform))
    ? intl.formatMessage(
      { id: "composer.validation.part_over_grapheme_limit", defaultMessage: "Part {part} exceeds the {limit} character limit" },
      { part, limit },
    )
    : intl.formatMessage(
      { id: "composer.validation.part_over_char_limit", defaultMessage: "Part {part} exceeds the {limit} character limit" },
      { part, limit },
    )
}

/** `multipartTextIssue`'s message alone. */
export function multipartTextError(
  intl: ValidationIntl, target: ValidationTarget, parts: PartInput[], blankRootOk = false,
): string | null {
  return multipartTextIssue(intl, target, parts, blankRootOk)?.message ?? null
}

/** The first part whose attachments a network refuses, as an issue. */
export function firstPartIssue<G>(
  groups: G[],
  check: (group: G, part: number | undefined) => string | null,
  isThread: boolean,
): ComposerIssue | null {
  for (let index = 0; index < groups.length; index++) {
    const message = check(groups[index], isThread ? index + 1 : undefined)
    if (message) return { message, part: index + 1 }
  }
  return null
}
