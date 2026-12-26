"use client"

import { useIntl } from "react-intl"
import { LuGhost } from "@/components/ui/reactIconsSubset"
import { GradientAiIcon } from "@/components/ui/gradient-ai-icon"
import { Button } from "@/components/ui/button"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { NetworkCounters, type NetworkCounterItem } from "@/components/post/NetworkCounters"
import { postLength } from "@/lib/postLength"
import { cn } from "@/lib/utils"
import type { ComposerView } from "@/components/post/composerContext"

/**
 * Under the editor: the assistant, the Threads ghost toggle when the post goes
 * to one Threads account, and on the right a count per ticked channel. The
 * post's own tools (media, AI image, B/I/U, emoji) are on its cards
 * (`PartCard`).
 */
export function ComposerToolbar({ c }: { c: ComposerView }) {
  const intl = useIntl()
  const {
    variantConnectors, effectivePartsFor, displayedContent, assistantBusy,
    ghostEligible, ghostDisabledReason, settingsForConnection, patchConnectionPlatformSettings,
    composerConnector, assistantOpen, setAssistantOpen, setActiveCopyTarget,
    setSharedCopyPinned, channels, pendingChannelIds, nothingToSchedule, isChannelLocked, shortenForChannel,
  } = c
  const isGhost = !!composerConnector && settingsForConnection(composerConnector.id).isGhost
  // Nothing ticked yet: one chip per network the user can post to, so the
  // limits show before a channel is picked.
  // An opened post whose deliveries still load counts its own saved channels;
  // one already sent (a Publish now) the channels it went to.
  const ticked = variantConnectors.length > 0
  const pending = channels.filter((connector) => pendingChannelIds.has(connector.id))
  const sent = nothingToSchedule ? channels.filter((connector) => isChannelLocked(connector.id)) : []
  const counted = ticked
    ? variantConnectors
    : pending.length > 0 ? pending : sent.length > 0 ? sent : channels.filter((connector, index) => channels.findIndex((other) => other.platform === connector.platform) === index)
  const counterItems: NetworkCounterItem[] = counted.map((connector) => ({
    connector,
    parts: ticked ? effectivePartsFor(connector.id).map((part) => part.content) : [displayedContent],
  }))

  return (
    <div
      data-testid="composer-toolbar"
      className="@container/toolbar flex shrink-0 flex-wrap items-center justify-between gap-2 border-t border-line2 pt-2.5"
    >
      <div className="flex flex-wrap items-center gap-1">
        {/* AI assistant: labelled, pressed while its column is open. */}
        <Button
          type="button"
          variant="outline"
          size="sm"
          data-testid="composer-assistant-toggle"
          onClick={() => setAssistantOpen((value) => !value)}
          aria-pressed={assistantOpen}
          className="h-8 gap-1.5 px-2.5 text-xs aria-pressed:border-spot-text/60 aria-pressed:bg-spot/15"
        >
          <GradientAiIcon className="size-4" />
          <span className="max-sm:sr-only">{intl.formatMessage({ id: "composer.account.ai_assistant", defaultMessage: "AI assistant" })}</span>
        </Button>
        {ghostEligible && composerConnector && (
          <Tooltip>
            <TooltipTrigger asChild>
              <span className="inline-flex">
                <Button
                  type="button"
                  variant={isGhost ? "secondary" : "ghost"}
                  size="sm"
                  aria-pressed={isGhost}
                  data-testid="composer-ghost"
                  disabled={!!ghostDisabledReason}
                  onClick={() => patchConnectionPlatformSettings(composerConnector.id, {
                    isGhost: !isGhost,
                    ...(!isGhost ? { topicTag: null } : {}),
                  })}
                  className={cn("h-8 gap-1.5 px-2 text-xs", !isGhost && "text-muted-foreground")}
                >
                  <LuGhost className="size-4" />
                  {intl.formatMessage({ id: "composer.toolbar.ghost", defaultMessage: "Ghost post" })}
                </Button>
              </span>
            </TooltipTrigger>
            <TooltipContent>
              {ghostDisabledReason
                ?? intl.formatMessage({ id: "post_studio.actions.ghost_active", defaultMessage: "Ghost post — disappears after 24h" })}
            </TooltipContent>
          </Tooltip>
        )}
      </div>
      {counterItems.length > 0 ? (
        <NetworkCounters
          items={counterItems}
          onShorten={ticked && !assistantBusy ? shortenForChannel : undefined}
          onSelect={ticked ? (id) => {
            setSharedCopyPinned(false)
            setActiveCopyTarget(id)
          } : undefined}
        />
      ) : (
        <span className="text-xs tabular-nums text-muted-foreground" data-testid="composer-plain-count">
          {intl.formatNumber(postLength(null, displayedContent))}
        </span>
      )}
    </div>
  )
}
