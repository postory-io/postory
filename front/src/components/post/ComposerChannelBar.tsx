"use client"

import { useLayoutEffect, useRef, useState } from "react"
import { AlertTriangle, Check, Loader2, Plus, Search, Trash2, X } from "lucide-react"
import { useIntl } from "react-intl"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { PlatformAvatar } from "@/components/ui/platform-avatar"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { useAccessState } from "@/hooks/useAccessState"
import { cn } from "@/lib/utils"
import { ChannelChecklist } from "@/components/post/ChannelChecklist"
import { isPublishableNetwork, openChannelSettings, type ChannelState } from "@/components/post/composerChannels"
import type { ComposerView } from "@/components/post/composerContext"
import type { ConnectorResponse } from "@/types/connector"
import { accountLabel, channelKindName, platformName } from "@/lib/platformNames"
import { cloudLines } from "@/lib/cloudLines";

/** An avatar's footprint in the row: 40px and its 8px gap. */
const SLOT = 48
const LINES = 2

/** What an avatar's state badge says, and its tone. */
function stateText(intl: ReturnType<typeof useIntl>, state: ChannelState, platform: string | null | undefined): string | null {
  switch (state) {
    case "reconnect":
      return intl.formatMessage({ id: "composer.channels.state_reconnect", defaultMessage: "Needs a reconnect to auto-publish (a reminder still works)" })
    case "published":
      return intl.formatMessage({ id: "composer.channels.state_published", defaultMessage: "Already published there" })
    case "deleted":
      return intl.formatMessage(
        { id: "calendar.post_card.deleted_from_platform", defaultMessage: "Deleted from {platform}" },
        { platform: platformName(platform, "account") },
      )
    case "publishing":
      return intl.formatMessage({ id: "composer.channels.state_publishing", defaultMessage: "Publishing now" })
    case "tiktok_inbox":
      return intl.formatMessage({ id: "tiktok.review.done_inbox", defaultMessage: "Sent to your TikTok inbox" })
    case "failed":
      return intl.formatMessage({ id: "composer.channels.state_failed", defaultMessage: "The last delivery failed" })
    default:
      return null
  }
}

/**
 * The channels on top: every account the post
 * can go to as an avatar; a click ticks or unticks it, and the ticked ones are
 * where the post goes. One it already went to keeps its check: with no ring it
 * is not sent there again, ticked it is, and a line under the row says so.
 * Up to two lines, then "+N" opens the full list with a
 * search and Select all; "+" connects another channel in a new tab.
 */
export function ComposerChannelBar({ c }: { c: ComposerView }) {
  const intl = useIntl()
  const {
    channels, channelStateOf, postConnectionIds, variantConnectionIds, toggleChannel, selectChannels, openReconnect,
    openConnectChannel, isChannelLocked, isChannelSent, channelGoesAgain, isBusy, connectors, pendingChannelIds, nothingToSchedule, maxChannels,
  } = c
  const { planFirst } = useAccessState()
  const connectChannel = () => {
    if (!planFirst()) openConnectChannel()
  }
  // Over the plan's channel limit the extra accounts are suspended: off the
  // row, but said, so a missing channel is never a mystery.
  const overLimitCount = connectors.filter((connector) =>
    connector.suspended && isPublishableNetwork(connector.platform) && !postConnectionIds.has(connector.id)).length
  const rowRef = useRef<HTMLDivElement>(null)
  const [perLine, setPerLine] = useState(12)
  useLayoutEffect(() => {
    const row = rowRef.current
    if (!row || typeof ResizeObserver === "undefined") return
    const measure = () => setPerLine(Math.max(3, Math.floor((row.clientWidth + 8) / SLOT)))
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(row)
    return () => observer.disconnect()
  }, [])

  // Two lines' worth, less the "+N" and "+" buttons; a ticked channel past the
  // cut is shown anyway, so a destination is never hidden.
  const room = perLine * LINES - 1
  const cut = channels.length > room ? room - 1 : channels.length
  const visible = channels.filter((channel, index) => index < cut || postConnectionIds.has(channel.id) || isChannelLocked(channel.id))
  const hiddenCount = channels.length - visible.length
  // A copy deleted from its network is what posting again is for: nothing to warn of.
  const again = channels.filter((channel) => channelGoesAgain(channel.id) && channelStateOf(channel) !== "deleted")

  return (
    <div className="flex flex-col gap-1.5" data-testid="composer-channels">
      <div ref={rowRef} className="flex flex-wrap items-center gap-2" role="group"
        aria-label={intl.formatMessage({ id: "composer.channels.label", defaultMessage: "Channels to post to" })}>
        {visible.map((connector) => (
          <ChannelAvatar
            key={connector.id}
            connector={connector}
            selected={!isChannelSent(connector.id) && (variantConnectionIds.has(connector.id) || pendingChannelIds.has(connector.id))}
            state={channelStateOf(connector)}
            sent={isChannelSent(connector.id)}
            pending={pendingChannelIds.has(connector.id)}
            disabled={isBusy || pendingChannelIds.has(connector.id)}
            onToggle={() => toggleChannel(connector.id)}
            onReconnect={() => openReconnect(connector.id)}
          />
        ))}
        {hiddenCount > 0 && (
          <ChannelOverflow
            channels={channels}
            hiddenCount={hiddenCount}
            selectedIds={new Set([...variantConnectionIds].filter((id) => !isChannelSent(id)))}
            sentIds={new Set(channels.filter((channel) => isChannelSent(channel.id)).map((channel) => channel.id))}
            onToggle={toggleChannel}
            onSelectAll={(ids) => selectChannels(ids)}
            max={maxChannels}
            disabled={isBusy}
          />
        )}
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              onClick={connectChannel}
              data-testid="composer-connect-channel"
              aria-label={intl.formatMessage({ id: "composer.channels.connect", defaultMessage: "Connect a channel (opens a new tab)" })}
              className="flex size-10 items-center justify-center rounded-full border border-dashed border-line2 text-muted-foreground transition-colors hover:border-spot-text hover:text-spot-text cursor-pointer"
            >
              <Plus className="size-4" />
            </button>
          </TooltipTrigger>
          <TooltipContent>
            {intl.formatMessage({ id: "composer.channels.connect", defaultMessage: "Connect a channel (opens a new tab)" })}
          </TooltipContent>
        </Tooltip>
        {channels.length === 0 && (
          <button
            type="button"
            onClick={connectChannel}
            className="tap-target text-sm text-spot-text hover:underline underline-offset-2 cursor-pointer"
          >
            {intl.formatMessage({ id: "composer.channels.connect_first", defaultMessage: "Connect a channel to post" })}
          </button>
        )}
      </div>
      {again.length > 0 && (
        <p role="status" className="flex items-start gap-1.5 text-xs text-wait-text" data-testid="composer-channels-again">
          <AlertTriangle className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
          {intl.formatMessage(
            { id: "composer.channels.again_warning", defaultMessage: "This post already went to {channels}. It will be published there again. Click the channel to leave it out." },
            { channels: intl.formatList(again.map((channel) => `${platformName(channel.platform, "account")} (${accountLabel(channel)})`)) },
          )}
        </p>
      )}
      {overLimitCount > 0 && cloudLines.composerChannelsHidden && (
        <p className="text-xs text-muted-foreground" data-testid="composer-channels-hidden">
          {cloudLines.composerChannelsHidden(intl.formatMessage, overLimitCount)}{" "}
          <button type="button" onClick={() => openChannelSettings()} className="tap-target cursor-pointer text-spot-text underline-offset-2 hover:underline">
            {intl.formatMessage({ id: "composer.channels.manage", defaultMessage: "Manage channels" })}
          </button>
        </p>
      )}
      {/* A post already sent (a Publish now) has its channels: no "pick where to post". */}
      {variantConnectionIds.size === 0 && pendingChannelIds.size === 0 && !nothingToSchedule && channels.length > 0 && (
        <p className="text-xs text-muted-foreground" data-testid="composer-channels-hint">
          {intl.formatMessage({ id: "composer.channels.pick_hint", defaultMessage: "Pick where to post" })}
        </p>
      )}
    </div>
  )
}

function ChannelAvatar({
  connector, selected, state, sent, pending = false, disabled, onToggle, onReconnect,
}: {
  connector: ConnectorResponse
  selected: boolean
  state: ChannelState
  /** The post already went there, or is going: its check says so, and nothing more is sent unless ticked. */
  sent: boolean
  /** The post's saved channel while its deliveries load: ticked, no action yet. */
  pending?: boolean
  disabled: boolean
  onToggle: () => void
  onReconnect: () => void
}) {
  const intl = useIntl()
  const note = stateText(intl, state, connector.platform)
  // The channel's kind beside it ("LinkedIn Personal"), as the channel picker names it.
  const name = `${accountLabel(connector)} · ${channelKindName(connector.platform, "account")}`
  const action = pending
    ? intl.formatMessage({ id: "composer.footer.reason_plan_loading", defaultMessage: "Loading this post's deliveries…" })
    : sent
      ? state === "publishing"
        ? null
        : intl.formatMessage({ id: "composer.channels.click_again", defaultMessage: "Click to publish there again" })
      : selected
      ? intl.formatMessage({ id: "composer.channels.click_remove", defaultMessage: "Click to remove" })
      : intl.formatMessage({ id: "composer.channels.click_add", defaultMessage: "Click to post here" })
  return (
    <span className="relative inline-flex">
      <Tooltip>
        <TooltipTrigger asChild>
          <button
            type="button"
            data-channel-id={connector.id}
            data-testid="composer-channel"
            data-state={state}
            aria-pressed={selected}
            aria-busy={pending || undefined}
            aria-label={[name, note].filter(Boolean).join(" — ")}
            disabled={disabled}
            onClick={onToggle}
            className={cn(
              // Exactly the avatar's circle (block, 40px): an inline button grew
              // by a line box, and its ring wrapped the badges off-centre.
              "relative block size-10 rounded-full transition-[opacity,filter] cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-spot-text focus-visible:ring-offset-2 focus-visible:ring-offset-background",
              !selected && !sent && "opacity-45 grayscale hover:opacity-80 hover:grayscale-0",
              state === "publishing" && "cursor-default",
              pending && "cursor-progress opacity-70",
            )}
          >
            {/* The selection ring is on the avatar circle itself; the network
                and state badges sit over it. */}
            <PlatformAvatar
              platform={connector.platform}
              avatarUrl={connector.platform_avatar_url}
              username={connector.platform_username}
              displayName={connector.platform_display_name}
              size={40}
              className={cn(selected && "ring-2 ring-spot-text ring-offset-2 ring-offset-background")}
            />
          </button>
        </TooltipTrigger>
        <TooltipContent className="max-w-64">
          <p className="font-medium">{name}</p>
          {note && <p>{note}</p>}
          {action && <p className="opacity-80">{action}</p>}
        </TooltipContent>
      </Tooltip>
      {state === "reconnect" ? (
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              onClick={onReconnect}
              data-testid="composer-channel-reconnect"
              aria-label={intl.formatMessage(
                { id: "composer.channels.reconnect_handle", defaultMessage: "Reconnect {handle}" },
                { handle: accountLabel(connector) },
              )}
              className="absolute -top-1 -right-1 flex size-[18px] items-center justify-center rounded-full bg-wait text-white ring-2 ring-background cursor-pointer pointer-coarse:-top-2 pointer-coarse:-right-2 pointer-coarse:size-6"
            >
              <AlertTriangle className="size-2.5" />
            </button>
          </TooltipTrigger>
          <TooltipContent>
            {intl.formatMessage({ id: "composer.channels.reconnect", defaultMessage: "Reconnect (this post stays)" })}
          </TooltipContent>
        </Tooltip>
      ) : state === "published" || state === "tiktok_inbox" ? (
        <span aria-hidden="true" className="pointer-events-none absolute -top-1 -right-1 flex size-[18px] items-center justify-center rounded-full bg-run text-white ring-2 ring-background">
          <Check className="size-2.5" />
        </span>
      ) : state === "deleted" ? (
        <span aria-hidden="true" className="pointer-events-none absolute -top-1 -right-1 flex size-[18px] items-center justify-center rounded-full bg-idle text-white ring-2 ring-background">
          <Trash2 className="size-2.5" />
        </span>
      ) : state === "publishing" ? (
        <span aria-hidden="true" className="pointer-events-none absolute -top-1 -right-1 flex size-[18px] items-center justify-center rounded-full bg-spot text-white ring-2 ring-background">
          <Loader2 className="size-2.5 animate-spin" />
        </span>
      ) : state === "failed" ? (
        <span aria-hidden="true" className="pointer-events-none absolute -top-1 -right-1 flex size-[18px] items-center justify-center rounded-full bg-block text-white ring-2 ring-background">
          <X className="size-2.5" />
        </span>
      ) : null}
    </span>
  )
}

function ChannelOverflow({
  channels, hiddenCount, selectedIds, sentIds, onToggle, onSelectAll, max, disabled,
}: {
  channels: ConnectorResponse[]
  hiddenCount: number
  selectedIds: ReadonlySet<string>
  /** Channels the post already went to, not picked again. */
  sentIds: ReadonlySet<string>
  onToggle: (id: string) => void
  onSelectAll: (ids: string[]) => void
  /** The post's channel cap: the API's 20, a Studio draft's 10. */
  max: number
  disabled: boolean
}) {
  const intl = useIntl()
  const [query, setQuery] = useState("")
  const needle = query.trim().toLowerCase()
  const shown = needle
    ? channels.filter((connector) => [connector.platform_username, connector.platform_display_name, connector.platform]
        .some((value) => value?.toLowerCase().includes(needle)))
    : channels
  return (
    <Popover onOpenChange={(open) => { if (!open) setQuery("") }}>
      <PopoverTrigger asChild>
        <button
          type="button"
          disabled={disabled}
          data-testid="composer-channels-more"
          aria-label={intl.formatMessage(
            { id: "composer.channels.more", defaultMessage: "{count, plural, one {# more channel} other {# more channels}}" },
            { count: hiddenCount },
          )}
          className="flex size-10 items-center justify-center rounded-full bg-muted text-xs font-medium text-foreground transition-colors hover:bg-muted/70 cursor-pointer"
        >
          +{hiddenCount}
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-72 p-2" data-testid="composer-channels-list">
        <div className="relative mb-2">
          <Search className="pointer-events-none absolute left-2 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={intl.formatMessage({ id: "composer.channels.search", defaultMessage: "Search channels" })}
            className="h-8 pl-7 text-sm"
          />
        </div>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="mb-1 h-7 w-full justify-start px-2 text-xs"
          onClick={() => onSelectAll(shown.map((connector) => connector.id))}
        >
          {intl.formatMessage({ id: "composer.channels.select_all", defaultMessage: "Select all" })}
        </Button>
        {channels.length > max && (
          <p className="mb-1 px-2 text-[11px] text-muted-foreground" data-testid="composer-channels-cap">
            {intl.formatMessage(
              { id: "composer.channels.cap_note", defaultMessage: "A post goes to up to {max} channels; Select all adds them only while they fit." },
              { max },
            )}
          </p>
        )}
        <ChannelChecklist
          className="max-h-64"
          onToggle={onToggle}
          rows={shown.map((connector) => ({
            account: connector,
            checked: selectedIds.has(connector.id),
            note: sentIds.has(connector.id)
              ? { text: intl.formatMessage({ id: "composer.channels.state_published", defaultMessage: "Already published there" }) }
              : undefined,
          }))}
          empty={(
            <li className="px-2 py-3 text-center text-xs text-muted-foreground">
              {intl.formatMessage({ id: "composer.channels.none_found", defaultMessage: "No channel matches" })}
            </li>
          )}
        />
      </PopoverContent>
    </Popover>
  )
}
