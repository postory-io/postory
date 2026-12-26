"use client"

import { useEffect } from "react"
import { useIntl } from "react-intl"
import { cn } from "@/lib/utils"
import { PlatformAvatar } from "@/components/ui/platform-avatar"
import { PlatformBadge } from "@/components/ui/platform-badge"
import { ThreadPreview } from "@/components/post/ThreadPreview"
import { NetworkCardSurface, NetworkPostCard } from "@/components/post/network-card/NetworkPostCard"
import { MediaAskAction } from "@/components/post/network-card/MediaAsk"
import { accountAuthor } from "@/components/post/network-card/oneAccount"
import { isCardPlatform } from "@/components/post/network-card/types"
import { PostTypePicker } from "@/components/post/PostTypePicker"
import { postTypeLabel } from "@/components/post/postTypeIssues"
import { isOutChannel, settingsPatch, settingsValues } from "@/components/post/ComposerNetworkSettings"
import { choicesPath, useChoiceLabel } from "@/components/post/AccountChoiceSelect"
import { settingFields } from "@/components/post/networkSettingsSchema"
import { previewDeliveryPlan } from "@/lib/deliveryPlanPreview"
import { postTypeFor, postTypes, previewLook, settingsSchema, threadMode } from "@/lib/networkLimits"
import { accountLabel } from "@/lib/platformNames"
import { networkName } from "@/lib/capabilities"
import type { ComposerView } from "@/components/post/composerContext"
import type { PostMedia } from "@/types/post"

/**
 * What one account's delivery will look like on its network: its thread with
 * the waits between parts, then its finisher and the first comment — the
 * composer's unsaved state run through the delivery plan's rules
 * (`previewDeliveryPlan`). A row of the channels' avatars picks the account and
 * is the editor's version tab too (one choice, both places); a network with no
 * threads (catalog `thread_mode` none) shows part 1 alone and says so.
 * The account's network draws it with its own card (`network-card/`): its
 * header, text fold, media, action row, thread rail and comments, on our one
 * card surface, with no invented counts; waits show in its time slot ("in 5m").
 * The account's post type (its own picker here when the network has several)
 * frames the media. No account, or a network with no card: our thread view.
 */
export function ComposerPreviewPane({ c }: { c: ComposerView }) {
  const { formatMessage } = useIntl()
  const {
    variantConnectors, activeCopyTarget, setActiveCopyTarget, setSharedCopyPinned, composerConnector,
    effectivePartsFor, canonicalParts, newPostMedia, threadMedia, threadInitialParts, settingsForConnection,
    firstComment, firstCommentDelaySeconds, commentOverrides, publishPrefs, ensurePublishPrefs, user,
    newPostIsGhost, initialPost, patchConnectionPlatformSettings, channelStateOf,
    setMode, assistantBusy, mediaDisabledForGhost, isPreparingMediaDraft, mediaIsUploading, openMediaMenu,
  } = c
  // Where the editor's Media menu is shut, or a file is already on its way, the empty frame's ask is no button (a Set keeps no media).
  const mediaShut = setMode || assistantBusy || mediaDisabledForGhost || isPreparingMediaDraft || mediaIsUploading
  const accounts = variantConnectors.length > 0 ? variantConnectors : composerConnector ? [composerConnector] : []
  // All channels previews the first; a channel's tab previews that channel.
  const connector = accounts.find((item) => item.id === activeCopyTarget) ?? accounts[0] ?? null
  const pick = (id: string) => {
    setSharedCopyPinned(false)
    setActiveCopyTarget(id)
  }

  useEffect(() => {
    if (connector) ensurePublishPrefs(connector.id)
  }, [connector, ensurePublishPrefs])

  const canonical = canonicalParts()
  const mediaById = new Map<string, PostMedia>(
    [...newPostMedia, ...threadMedia, ...threadInitialParts.flatMap((part) => part.media)]
      .map((item) => [item.id, item]),
  )
  const accountParts = connector ? effectivePartsFor(connector.id) : canonical
  const plan = previewDeliveryPlan({
    platform: connector?.platform,
    parts: accountParts.map((part, index) => ({
      content: part.content,
      // Media and waits belong to the shared parts, by position.
      media: (canonical[index]?.mediaIds ?? [])
        .map((id) => mediaById.get(id))
        .filter((item): item is PostMedia => !!item),
      delaySeconds: canonical[index]?.delaySeconds ?? null,
    })),
    isGhost: connector ? settingsForConnection(connector.id).isGhost : newPostIsGhost,
    // A reply to a received reply sends its own parts only (`post_plan.effective_delivery_plan`).
    isReply: !!initialPost?.replyTo,
    prefs: connector ? publishPrefs[connector.id] : null,
    firstComment,
    firstCommentDelaySeconds,
    commentOverride: connector ? commentOverrides[connector.id] : undefined,
  })
  // The network inside a sentence ("on LinkedIn", never its channel label "LinkedIn Personal").
  const network = connector ? networkName(connector.platform) : null
  const onePostOnly = !!connector && threadMode(connector.platform) === "none"
  const threadParts = plan.filter((part) => (part.kind ?? "thread") === "thread")
  const dropsParts = onePostOnly && threadParts.length > 1
  const parts = dropsParts ? [threadParts[0]] : plan
  const empty = parts.every((part) => !part.content.trim() && part.media.length === 0)
  const settings = connector ? settingsForConnection(connector.id) : null
  const values = settings ? settingsValues(settings) : null
  const typeValue = values?.post_type
  // The card draws the account's settings (a Pin's title, link and board; a toot's warning).
  const choiceField = connector
    ? settingFields(connector.platform, settingsSchema(connector.platform)).find((field) => field.widget === "account_choice" && field.optionsPath)
    : undefined
  const choiceLabel = useChoiceLabel(
    connector && choiceField?.optionsPath ? choicesPath(choiceField.optionsPath, connector.id) : null,
    choiceField && values ? values[choiceField.name] : null,
  )
  // None chosen, part 1's media decide it, as at send (Instagram's 2+ a carousel).
  const firstItems = plan[0]?.media.length ?? 0
  const postType = connector ? postTypeFor(connector.platform, typeValue, firstItems, plan[0]?.media[0]?.mediaType) : null
  // A delivery already out keeps the type it went out as: no picker to toggle.
  const several = connector ? postTypes(connector.platform).length > 1 && !isOutChannel(channelStateOf(connector)) : false
  const typeName = connector && postType ? postTypeLabel({ formatMessage }, connector.platform, postType) : null
  const look = connector ? previewLook(connector.platform) : "thread"

  return (
    <div data-testid="composer-preview" data-platform={connector?.platform} className="flex flex-col gap-3">
      {accounts.length > 1 && (
        <div className="flex flex-wrap items-center gap-3" role="group" aria-label={formatMessage({ id: "composer.preview.pick_account", defaultMessage: "Preview as" })}>
          {accounts.map((item) => (
            <button
              key={item.id}
              type="button"
              data-testid="composer-preview-account"
              onClick={() => pick(item.id)}
              aria-pressed={item.id === connector?.id}
              // Its own words: the channel row above already has "@handle · X".
              aria-label={formatMessage(
                { id: "composer.preview.account", defaultMessage: "Preview for {handle} on {network}" },
                { handle: accountLabel(item), network: networkName(item.platform) },
              )}
              className={cn(
                "tap-target inline-flex rounded-full transition-opacity cursor-pointer",
                item.id !== connector?.id && "opacity-60 hover:opacity-100",
              )}
            >
              {/* The ring is on the avatar circle itself, as in the channel row:
                  on the button it paints an oval under the network badge. */}
              <PlatformAvatar
                platform={item.platform}
                avatarUrl={item.platform_avatar_url}
                username={item.platform_username}
                displayName={item.platform_display_name}
                size={24}
                className={cn(item.id === connector?.id && "ring-2 ring-spot-text ring-offset-2 ring-offset-background")}
              />
            </button>
          ))}
        </div>
      )}
      {connector && network && (
        <p className="flex items-center gap-1.5 text-xs text-muted-foreground" data-testid="composer-preview-network">
          <PlatformBadge platform={connector.platform} size={14} />
          {formatMessage({ id: "composer.preview.on_network", defaultMessage: "How it looks on {network}" }, { network })}
        </p>
      )}
      {/* An own version of several parts on a network that posts one: the same
          block as its tab and Schedule (useComposerValidation). Without its own
          version it takes part 1 alone (`effectivePartsFor`). */}
      {dropsParts && connector && (
        <p role="note" data-testid="composer-preview-first-only" className="rounded-md border border-border bg-muted/40 px-2.5 py-1.5 text-xs text-block-text">
          {formatMessage(
            { id: "composer.preview.needs_own_version", defaultMessage: "{network} posts one part: give it its own one-part version on its tab — until then it can't be scheduled." },
            { network: networkName(connector.platform) },
          )}
        </p>
      )}
      {connector && settings && several && (
        <PostTypePicker
          platform={connector.platform}
          value={typeValue}
          itemCount={firstItems}
          mediaKind={plan[0]?.media[0]?.mediaType}
          onChange={(id) => patchConnectionPlatformSettings(connector.id, settingsPatch(settings, { post_type: id }))}
          label={formatMessage({ id: "posts.platform_settings.post_type", defaultMessage: "Post type" })}
        />
      )}
      {connector && network && isCardPlatform(connector.platform) && (look === "media_first" || !empty) ? (
        // Media leads on a media-first network: its empty frame says what to add, before any text.
        <MediaAskAction onAdd={mediaShut ? null : openMediaMenu}>
          <NetworkCardSurface>
            <NetworkPostCard
              post={{
                platform: connector.platform,
                author: accountAuthor(connector),
                parts,
                // No counts of our own making: the icons alone until it is out.
                stats: null,
                time: formatMessage({ id: "network_card.time_now", defaultMessage: "now" }),
                postType,
                postTypeLabel: typeName,
                settings: values,
                choiceLabel,
              }}
            />
          </NetworkCardSurface>
        </MediaAskAction>
      ) : empty ? (
        <p className="text-xs text-muted-foreground">
          {formatMessage({ id: "composer.preview.empty", defaultMessage: "Start writing to see the preview." })}
        </p>
      ) : (
        <ThreadPreview
          parts={parts}
          platform={connector?.platform ?? null}
          userName={connector?.platform_username ?? user?.name}
          userAvatarUrl={connector?.platform_avatar_url ?? user?.avatar_url}
          verifiedType={connector?.verified_type}
          alwaysExpanded
          density="full"
        />
      )}
    </div>
  )
}
