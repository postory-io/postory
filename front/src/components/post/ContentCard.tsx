"use client"

import { useState, useRef, useCallback, useEffect } from "react"
import { Loader2, UserX } from "lucide-react"
import { useIntl } from "react-intl"
import { getAiModelIcon } from "@/utils/referenceIcons"
import { Tooltip, TooltipTrigger, TooltipContent, Hint } from "@/components/ui/tooltip"
import { useReferenceData } from "@/hooks/useReferenceData"
import { cn } from "@/lib/utils"
import { autoSizeTextarea } from "@/lib/autoSizeTextarea"
import { Card, CardContent } from "@/components/ui/card"
import { Textarea } from "@/components/ui/textarea"
import { useAuth } from "@/hooks/useAuth"
import { useTextSelection } from "@/hooks/useTextSelection"
import { FloatingEditButton } from "@/components/post/FloatingEditButton"
import { TopicTagInput } from "@/components/post/TopicTagInput"
import { CommunityIdInput } from "@/components/post/CommunityIdInput"
import { ContentCardFooter } from "@/components/post/ContentCardFooter"
import { AccountIdentity, PlatformAvatar } from "@/components/ui/platform-avatar"
import { VerifiedBadge } from "@/components/ui/verified-badge"
import {
  MultiAccountAvatar,
  MultiAccountCopyBanner,
  MultiAccountLabel,
} from "@/components/post/MultiAccountPostContext"
import {
  ResponsiveDropdown,
  ResponsiveDropdownTrigger,
  ResponsiveDropdownContent,
  ResponsiveDropdownItem,
} from "@/components/ui/responsive-dropdown"
import type { ConnectorResponse } from "@/types/connector"
import { NetworkPostCard } from "@/components/post/network-card/NetworkPostCard"
import { CardMediaCap } from "@/components/post/network-card/mediaCap"
import { postTypeLabel } from "@/components/post/postTypeIssues"
import { postTypeFor } from "@/lib/networkLimits"
import type { CardPlatform, CarouselEdit } from "@/components/post/network-card/types"
import type { PostMedia } from "@/types/post"
import type { StudioAccountRef } from "@/components/studio/workspace/types"
import type { CardTitle } from "@/components/post/useCardTitle"

export interface ContentCardProps {
  content: string
  /**
   * `data-testid` for the body textarea. Defaulted rather than optional so the
   * post body is addressable on every surface that renders a card; the chat
   * posts panel overrides it to `session-post-body`, because a spec that walks
   * a generated post into the drafts list has to tell the two apart.
   */
  bodyTestId?: string
  model: string | null
  isSelected?: boolean
  isDisabled?: boolean
  isProcessing?: boolean
  isSaving?: boolean
  className?: string
  onContentChange?: (value: string) => void
  onBlur?: () => void
  /** Placeholder for the content textarea when the card is editable + empty. */
  placeholder?: string
  onCardClick?: () => void
  onQuoteText?: (text: string) => void
  headerActions?: React.ReactNode
  /** Few header actions (the Studio card's Remove and ⋮): on phones they stay on the name's
   *  row, and the topic and community wrap visibly under the name instead. */
  inlineHeaderActions?: boolean
  /** A band across the card's top (the posts list's source strip). */
  topStrip?: React.ReactNode
  /** Stands in for the account avatar (the posts list's stacked avatars of a post on several accounts). */
  avatarSlot?: React.ReactNode
  /** At the foot of the avatar column, the card's bottom-left corner (the chat card's select checkbox). */
  cornerSlot?: React.ReactNode
  /** A status glyph at the start of the header's actions (the posts list's). */
  statusSlot?: React.ReactNode
  /** Stands in for the header's name and account picker (the chat card's checkbox list of accounts). */
  accountPicker?: React.ReactNode
  /** Under the post and its media, above the footer (the chat card's Settings panel). */
  belowBody?: React.ReactNode
  footerActions?: React.ReactNode
  /**
   * The post card's quick buttons in their one order (`PostCardQuickBar`):
   * in place of `footerActions`, the built-in Copy and the Ghost toggle.
   */
  quickBar?: React.ReactNode
  /** Actions rendered after the built-in Copy button, at the very end of the row. */
  trailingFooterActions?: React.ReactNode
  mediaGallery?: React.ReactNode
  userName?: string
  userAvatarUrl?: string | null
  verifiedType?: string | null
  platform?: string | null
  /** The target account's own per-post limit, when one account is known
   *  (`accountPublishCharLimit`); else the footer uses the platform's. */
  charLimit?: number
  /** The platform the footer counts in, where it differs from `platform` (the strictest of several accounts). */
  counterPlatform?: string | null
  topicTag?: string | null
  onTopicTagChange?: (value: string | null) => void
  onTopicTagBlur?: (value: string | null) => void
  communityId?: string | null
  onCommunityIdChange?: (value: string | null) => void
  onCommunityIdBlur?: (value: string | null) => void
  shareWithFollowers?: boolean
  onShareWithFollowersChange?: (value: boolean) => void
  /** Ghost post toggle (Threads-only). Rendered in the footer toolbar when `onGhostChange` is provided. */
  isGhost?: boolean
  onGhostChange?: (value: boolean) => void
  /** When set, the Ghost toggle is disabled with this string as its tooltip (e.g. has media / is a thread). */
  ghostDisabledReason?: string | null
  createdAt?: string
  /** A word before the footer date ("Created"), where another date sits near it. */
  createdLabel?: string
  connectors?: ConnectorResponse[]
  onAccountChange?: (connectorId: string) => void
  /** When provided (and an account is selected), the account dropdown gets a
   *  "No account" item that clears the post's selected account. */
  onAccountClear?: () => void
  /** Multi-account delivery context. When >1, the card renders a neutral
   * identity instead of implying that the post belongs to one platform. */
  deliveryAccountCount?: number
  /** The delivery accounts themselves, for a multi-channel card's avatars (the count stays the truth when some are not loaded). */
  deliveryAccounts?: StudioAccountRef[]
  /** Number of delivery accounts with their own copy override. */
  customizedAccountCount?: number
  /** Opens the full composer where shared and per-account versions are edited. */
  onManageDelivery?: () => void
  deliveryContextTitle?: string
  deliveryContextDescription?: string
  deliveryAccountBadge?: string
  /**
   * Rendered just above the body. Used for the "Versions for @a, @b" hint on a
   * post that stores per-account copy but has no delivery context to show it in.
   */
  versionsBanner?: React.ReactNode
  /** Rendered just above the body on every card (single or multi-account): a
   *  notice that has to be seen where the text is, e.g. parts over the account's limit. */
  bodyNotice?: React.ReactNode
  /**
   * Thread mode. When `threadSlot` is provided, the body renders it (a
   * ThreadComposer in edit mode, or a ThreadPreview in read mode) instead of
   * the single-content textarea. The `content`/`onContentChange` props are
   * ignored in thread mode. `threadMeta` drives the header badge + footer count.
   */
  threadSlot?: React.ReactNode
  threadMeta?: { partCount: number; totalChars: number }
  /**
   * The post goes to one account (`oneAccountNetwork`): a single post's body is
   * drawn in that network's card — the editable text and media in its place,
   * its link card and action row under them. Null: our own body.
   */
  network?: CardPlatform | null
  /** The account's stored post type (an Instagram reel or story): the network card's frame and caption. */
  cardPostType?: unknown
  /** The account's network settings, by the provider's names: the network card draws them. */
  cardSettings?: Record<string, unknown> | null
  /**
   * Not yet published: the network card reads "now" and its action icons carry
   * no counts, as a real post with none yet (no made-up
   * numbers); a sent post shows no time here (its date is the host's).
   */
  unsent?: boolean
  /**
   * The posts list's preview (#11, #14): read only — no
   * account picker, inputs or footer tools — and a click anywhere on it, its
   * text too, is the card's click (`onCardClick`, the composer). The name
   * keeps a readable width beside the actions, a thread's badge sits under
   * it, and the media stand no taller than a list card's cap.
   */
  preview?: boolean
  /**
   * The post's media as the network card draws it until a click opens the editor.
   * Absent (an upload in flight): the host's gallery stands in, so its progress shows.
   */
  cardMedia?: PostMedia[]
  /** The read card's carousel controls (move or remove the shown slide), the host's media edits. */
  cardMediaEdit?: CarouselEdit
  /** The network's title, editable while the body is (a YouTube video's, a Pin's). */
  cardTitle?: CardTitle
}

function UserAvatar({
  name,
  avatarUrl,
  platform,
}: {
  name: string | null
  avatarUrl: string | null
  platform?: string | null
}) {
  // AccountAvatar falls back to initials when the cached social-CDN URL has
  // expired (Threads/IG `oe=` links go 403) — next/image would render a broken
  // alt-text sliver instead.
  return (
    <PlatformAvatar
      platform={platform}
      avatarUrl={avatarUrl}
      username={name ?? "U"}
      // `name` is the connector's handle for a social card and the app user's
      // real name otherwise — either way it is the best initials source there
      // is here, and a two-word name now yields both initials.
      displayName={name}
      size={36}
    />
  )
}

const stopClick = (e: { stopPropagation: () => void }) => e.stopPropagation()

export function ContentCard({
  content,
  bodyTestId = "post-body",
  model,
  isSelected = false,
  isDisabled = false,
  isProcessing = false,
  isSaving = false,
  className,
  onContentChange,
  onBlur,
  placeholder,
  onCardClick,
  onQuoteText,
  headerActions,
  inlineHeaderActions = false,
  topStrip,
  avatarSlot,
  cornerSlot,
  statusSlot,
  accountPicker,
  belowBody,
  footerActions,
  quickBar,
  trailingFooterActions,
  mediaGallery,
  userName,
  userAvatarUrl,
  verifiedType,
  platform,
  charLimit,
  counterPlatform,
  topicTag,
  onTopicTagChange,
  onTopicTagBlur,
  communityId,
  onCommunityIdChange,
  onCommunityIdBlur,
  shareWithFollowers = true,
  onShareWithFollowersChange,
  isGhost = false,
  onGhostChange,
  ghostDisabledReason,
  createdAt,
  createdLabel,
  connectors,
  onAccountChange,
  onAccountClear,
  deliveryAccountCount = 0,
  deliveryAccounts,
  customizedAccountCount = 0,
  onManageDelivery,
  deliveryContextTitle,
  deliveryContextDescription,
  deliveryAccountBadge,
  versionsBanner,
  bodyNotice,
  threadSlot,
  threadMeta,
  network = null,
  unsent = false,
  preview = false,
  cardPostType,
  cardSettings,
  cardMedia,
  cardMediaEdit,
  cardTitle,
}: ContentCardProps) {
  const { user } = useAuth()
  const isThread = threadSlot !== undefined
  const threadTotalChars = threadMeta?.totalChars ?? 0
  const isSocialAccount = userName !== undefined
  const isMultiAccount = deliveryAccountCount > 1
  const hasAccountPicker = !!(connectors && connectors.length > 0 && onAccountChange)
  // A live state badge ("Publishing") beside the name: the header wraps so the
  // badge keeps its full width and the actions drop to their own line.
  const showsAccountBadge = !isMultiAccount && !hasAccountPicker && deliveryAccountCount === 1 && !!deliveryAccountBadge
  const displayName = isSocialAccount ? (userName ?? null) : (user?.name ?? null)
  const displayAvatar = isSocialAccount ? (userAvatarUrl ?? null) : (user?.avatar_url ?? null)
  const { data: refs } = useReferenceData()
  const modelName = model
    ? refs?.aiModels.find((m) => m.slug === model)?.name ?? model
    : null
  const intl = useIntl()
  const nameShown = displayName || intl.formatMessage({ id: "posts.card.user_fallback", defaultMessage: "User" })
  const [isExpanded, setIsExpanded] = useState(false)
  const [isFocused, setIsFocused] = useState(false)
  // One account: the network's own post until the card is clicked, then the editor (owner 11-24).
  const [bodyEditing, setBodyEditing] = useState(false)
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const titleRef = useRef<HTMLTextAreaElement>(null)
  // The field the opening click was on.
  const openOnRef = useRef<"title" | undefined>(undefined)
  const cardRef = useRef<HTMLDivElement>(null)
  const { selectedText, rect, clearSelection } = useTextSelection(textareaRef, cardRef)

  const isTruncatable = content.length > 500 && !isFocused
  const displayContent = isTruncatable && !isExpanded ? content.slice(0, 500) : content

  // Fallback auto-resize where `field-sizing: content` is unsupported. The
  // helper keeps the guard and restores the surrounding scroll around the
  // collapse — measuring by shrinking the element clamps every scrollable
  // ancestor's scrollTop, which showed up as the view jumping while typing.
  useEffect(() => {
    autoSizeTextarea(textareaRef.current)
  }, [displayContent])

  // A click on the network's post opens the editor with the caret at the end.
  useEffect(() => {
    const textarea = (openOnRef.current === "title" && titleRef.current) || textareaRef.current
    if (!bodyEditing || !textarea) return
    textarea.focus()
    textarea.setSelectionRange(textarea.value.length, textarea.value.length)
  }, [bodyEditing])

  const handleEditClick = useCallback(() => {
    if (!onQuoteText) return
    const textarea = textareaRef.current
    if (!textarea) return
    const { selectionStart, selectionEnd, value } = textarea
    const text = value.substring(selectionStart, selectionEnd).trim()
    if (text) {
      onQuoteText(text)
      clearSelection()
    }
  }, [onQuoteText, clearSelection])

  // A single post's editable text, whoever draws the body around it. A
  // preview's is plain text, clamped: a click on it opens the card.
  const singleBody = preview ? (
    <p data-testid={bodyTestId} className="line-clamp-[12] whitespace-pre-wrap text-md leading-relaxed [overflow-wrap:anywhere]">
      {content}
    </p>
  ) : (
    <>
      <Textarea
        ref={textareaRef}
        data-testid={bodyTestId}
        value={displayContent}
        placeholder={placeholder}
        onChange={onContentChange ? (e) => onContentChange(e.target.value) : undefined}
        onFocus={() => setIsFocused(true)}
        onBlur={(e) => {
          setIsFocused(false)
          setIsExpanded(false)
          if (!cardRef.current?.contains(e.relatedTarget as Node | null)) setBodyEditing(false)
          onBlur?.()
        }}
        readOnly={isProcessing || isDisabled || !onContentChange}
        className={cn(
          "resize-none rounded-none border-0 bg-transparent p-0 text-md md:text-md leading-relaxed shadow-none focus-visible:ring-0 field-sizing-content min-h-0 overflow-hidden",
          isProcessing && "cursor-not-allowed"
        )}
        onClick={(e) => e.stopPropagation()}
      />

      {isTruncatable && (
        <button
          type="button"
          className="text-sm text-spot-text hover:underline cursor-pointer bg-transparent border-none p-0 text-left self-start"
          onClick={(e) => {
            e.stopPropagation()
            setIsExpanded(!isExpanded)
          }}
        >
          {isExpanded
            ? intl.formatMessage({ id: "posts.card.show_less", defaultMessage: "Show less" })
            : intl.formatMessage({ id: "posts.card.show_more", defaultMessage: "Show more" })}
        </button>
      )}

      {selectedText && rect && onQuoteText && (
        <FloatingEditButton rect={rect} onClick={handleEditClick} anchorRef={cardRef} />
      )}
    </>
  )
  const networkBody = !isThread && !isMultiAccount ? network : null
  const canEditBody = Boolean(onContentChange) && !isProcessing && !isDisabled
  // One account: the network draws its own post until a click opens the editor (owner 11-24).
  const networkReading = networkBody !== null && !(bodyEditing && canEditBody)
  const readMedia = networkReading && cardMedia ? cardMedia : null
  // None stored: part 1's media decide it, as at send (Instagram's 2+ a carousel).
  const readPostType = readMedia && networkBody ? postTypeFor(networkBody, cardPostType, readMedia.length, readMedia[0]?.mediaType) : null

  // The network's title, edited beside the description: one line that wraps, Enter goes on to the description.
  const titleField = cardTitle && !networkReading ? (
    <Textarea
      ref={titleRef}
      rows={1}
      data-testid="card-title-input"
      aria-label={intl.formatMessage({ id: "network_card.yt.title_label", defaultMessage: "Title" })}
      placeholder={intl.formatMessage({ id: "network_card.yt.add_title", defaultMessage: "Add a title" })}
      value={cardTitle.value}
      maxLength={cardTitle.maxLength}
      readOnly={!canEditBody}
      // No line breaks or angle brackets: YouTube refuses them in a title.
      onChange={(e) => cardTitle.onChange(e.target.value.replace(/[\r\n]+/g, " ").replace(/[<>]/g, ""))}
      onKeyDown={(e) => {
        if (e.key !== "Enter" || e.nativeEvent.isComposing) return
        e.preventDefault()
        textareaRef.current?.focus()
      }}
      onBlur={(e) => {
        if (!cardRef.current?.contains(e.relatedTarget as Node | null)) setBodyEditing(false)
        cardTitle.onSave()
      }}
      onClick={(e) => e.stopPropagation()}
      className="resize-none rounded-none border-0 bg-transparent p-0 text-[length:inherit] md:text-[length:inherit] font-[inherit] leading-[inherit] shadow-none focus-visible:ring-0 dark:bg-transparent field-sizing-content min-h-0 overflow-hidden"
    />
  ) : undefined

  // Not on a phone: beside the edit icons it cut the account's name to "po…"; the footer
  // still counts the parts.
  const threadBadge = isThread && threadMeta ? (
    <span className="inline-flex items-center gap-1 max-sm:hidden rounded-lg border border-line2 bg-panel px-1.5 py-0.5 text-[11px] text-dim">
      {intl.formatMessage(
        { id: "posts.card.thread_parts", defaultMessage: "Thread · {count, plural, one {# part} other {# parts}}" },
        { count: threadMeta.partCount },
      )}
    </span>
  ) : null
  const maybeCapped = (node: React.ReactNode) => (preview ? <CardMediaCap>{node}</CardMediaCap> : node)

  return (
    <Card
      ref={cardRef}
      translate="no"
      className={cn(
        // gap-0: the base Card's gap-6 would open 24px between the list's top strip and the content.
        "group w-full transition-all p-0 gap-0 notranslate",
        onCardClick && "cursor-pointer",
        isSelected
          ? "border-spot-text ring-2 ring-spot-text/25"
          : onCardClick && "hover:border-spot-text/60",
        isProcessing && "opacity-50 cursor-not-allowed hover:border-border",
        isDisabled && "opacity-60 cursor-not-allowed",
        className
      )}
      onClick={(e) => {
        if (isProcessing || isDisabled || !onCardClick) return
        // Don't toggle selection when clicking interactive elements inside the card
        const target = e.target as HTMLElement
        if (target.closest("button, a, input, textarea, select, [role=menuitem], [role=option], [data-radix-collection-item]")) return
        onCardClick()
      }}
    >
      {topStrip}
      <CardContent className="flex gap-3 p-4">
        <div className="flex flex-col items-center gap-1.5">
          {/* data-card-avatar: a thread's rail (ThreadPreview) runs up to it. */}
          <div data-card-avatar className="relative z-10">
            {avatarSlot ?? (isMultiAccount ? (
              <MultiAccountAvatar accounts={deliveryAccounts} />
            ) : (
              <UserAvatar name={displayName} avatarUrl={displayAvatar} platform={platform} />
            ))}
          </div>
          {model && (
            <Tooltip>
              <TooltipTrigger asChild>
                <div className="relative z-10 flex items-center cursor-default mt-1 bg-card">
                  {(() => {
                    const ModelIcon = getAiModelIcon(model);
                    return <ModelIcon className="size-3.5 text-muted-foreground" />;
                  })()}
                </div>
              </TooltipTrigger>
              <TooltipContent>{modelName}</TooltipContent>
            </Tooltip>
          )}
          {cornerSlot && <div className="mt-auto flex justify-center pt-2">{cornerSlot}</div>}
        </div>

        <div className="flex min-w-0 flex-1 flex-col gap-2">
          {preview ? (
            // The preview's header: the name keeps a readable width (it never
            // gives way to the actions), a thread's badge sits under it. Where
            // both do not fit (a phone's 44px targets) the actions go whole
            // onto their own row under the name.
            <div data-testid="content-card-preview-header" className="@container flex min-w-0 flex-wrap items-start gap-x-2 gap-y-1">
              <div className="flex min-w-[7.5rem] flex-1 flex-col items-start gap-1">
                <div className="flex h-6 w-full min-w-0 items-center gap-x-1.5 text-sm">
                  {isMultiAccount ? (
                    <MultiAccountLabel accountCount={deliveryAccountCount} accounts={deliveryAccounts} />
                  ) : (
                    <span className="inline-flex min-w-0 items-center gap-0.5 font-semibold text-foreground">
                      <Hint content={nameShown} clipped>
                        <span className="truncate">{nameShown}</span>
                      </Hint>
                      <VerifiedBadge type={verifiedType} />
                      {showsAccountBadge && (
                        <span className="ml-1 shrink-0 whitespace-nowrap rounded-xl border border-line2 bg-panel px-1.5 py-0.5 text-[11px] text-dim">
                          {deliveryAccountBadge}
                        </span>
                      )}
                    </span>
                  )}
                  {(topicTag || communityId) && (
                    <span className="flex min-w-0 shrink items-center gap-1 text-xs text-muted-foreground">
                      <span aria-hidden className="shrink-0">&gt;</span>
                      <span className="truncate">{topicTag || communityId}</span>
                    </span>
                  )}
                </div>
                {threadBadge}
              </div>
              {/* Its menus and dialogs portal out, yet React bubbles their clicks here: never the card's open. */}
              <div className="ml-auto flex shrink-0 items-center gap-1" onClick={stopClick} onKeyDown={stopClick}>
                {isSaving && <Loader2 className="size-4 animate-spin text-muted-foreground" />}
                {statusSlot}
                {headerActions}
              </div>
            </div>
          ) : (
            // Phones: the 5-icon action strip drops to its own row and grows to a
            // real tap target; sm+ keeps the single 24px row unchanged.
            <div className={cn(
              "@container relative flex flex-wrap items-center justify-between gap-x-2 gap-y-1",
              !showsAccountBadge && "sm:flex-nowrap",
              inlineHeaderActions && !showsAccountBadge && "max-sm:flex-nowrap max-sm:items-start",
            )}>
              {/* One 24px line: the account keeps its room; the topic and the
                  community wrap onto a second, clipped line when they do not fit
                  beside it, whole — never cut to "user_9d… > Add …". */}
              <div className={cn(
                "flex h-6 min-w-0 flex-wrap content-start items-center gap-x-1.5 gap-y-4 overflow-clip py-0.5 text-sm",
                inlineHeaderActions && !showsAccountBadge ? "max-sm:h-auto max-sm:min-h-9 max-sm:flex-1 max-sm:content-center max-sm:gap-y-1" : "w-full sm:w-auto",
              )}>
                {accountPicker ? (
                  accountPicker
                ) : isMultiAccount ? (
                  <MultiAccountLabel accountCount={deliveryAccountCount} accounts={deliveryAccounts} />
                ) : hasAccountPicker && connectors && onAccountChange ? (
                  <ResponsiveDropdown>
                    <ResponsiveDropdownTrigger asChild>
                      <button
                        type="button"
                        className="inline-flex items-center gap-0.5 font-semibold text-foreground hover:underline cursor-pointer bg-transparent border-none p-0 text-sm text-left min-w-0"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <span className="truncate">{nameShown}</span>
                        <VerifiedBadge type={verifiedType} />
                      </button>
                    </ResponsiveDropdownTrigger>
                    <ResponsiveDropdownContent align="start">
                      {connectors.map((connector) => (
                        <ResponsiveDropdownItem
                          key={connector.id}
                          onClick={() => onAccountChange(connector.id)}
                        >
                          <AccountIdentity
                            platform={connector.platform}
                            avatarUrl={connector.platform_avatar_url}
                            username={connector.platform_username}
                            displayName={connector.platform_display_name}
                            verifiedType={connector.verified_type}
                            size={20}
                          />
                        </ResponsiveDropdownItem>
                      ))}
                      {onAccountClear && isSocialAccount && (
                        <ResponsiveDropdownItem onClick={() => onAccountClear()}>
                          <span className="flex items-center gap-2 text-muted-foreground">
                            <span className="flex size-5 items-center justify-center">
                              <UserX className="size-4" />
                            </span>
                            {intl.formatMessage({ id: "posts.card.no_account", defaultMessage: "No channel" })}
                          </span>
                        </ResponsiveDropdownItem>
                      )}
                    </ResponsiveDropdownContent>
                  </ResponsiveDropdown>
                ) : (
                  <span className="inline-flex items-center gap-0.5 font-semibold text-foreground min-w-0">
                    <Hint content={nameShown} clipped>
                      <span className="truncate">{nameShown}</span>
                    </Hint>
                    <VerifiedBadge type={verifiedType} />
                    {/* Only a live state ("Publishing") earns a badge here: the avatar and
                        name already say which account delivers. The badge keeps its full
                        width; only the name truncates. */}
                    {showsAccountBadge && (
                      <span className="ml-1 shrink-0 whitespace-nowrap rounded-xl border border-line2 bg-panel px-1.5 py-0.5 text-[11px] text-dim">
                        {deliveryAccountBadge}
                      </span>
                    )}
                  </span>
                )}
                {onTopicTagChange && isGhost ? (
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <span className="flex shrink-0 items-center gap-1">
                        <span className="text-muted-foreground shrink-0">&gt;</span>
                        <TopicTagInput
                          value={topicTag ?? null}
                          onChange={onTopicTagChange}
                          disabled
                        />
                      </span>
                    </TooltipTrigger>
                    <TooltipContent>
                      {intl.formatMessage({ id: "posts.card.ghost_unavailable", defaultMessage: "Not available for ghost posts" })}
                    </TooltipContent>
                  </Tooltip>
                ) : onTopicTagChange ? (
                  <span className="flex shrink-0 items-center gap-1">
                    <span className="text-muted-foreground shrink-0">&gt;</span>
                    <TopicTagInput
                      value={topicTag ?? null}
                      onChange={onTopicTagChange}
                      onBlur={onTopicTagBlur}
                      disabled={isProcessing}
                    />
                  </span>
                ) : topicTag ? (
                  <span className="flex shrink-0 items-center gap-1">
                    <span className="text-muted-foreground shrink-0">&gt;</span>
                    <span className="max-w-[120px] truncate text-xs text-muted-foreground">{topicTag}</span>
                  </span>
                ) : null}
                {onCommunityIdChange ? (
                  <span className="flex shrink-0 items-center gap-1">
                    <span className="text-muted-foreground shrink-0">&gt;</span>
                    <CommunityIdInput
                      value={communityId ?? null}
                      onChange={onCommunityIdChange}
                      onBlur={onCommunityIdBlur}
                      disabled={isProcessing}
                    />
                  </span>
                ) : communityId ? (
                  <span className="flex shrink-0 items-center gap-1">
                    <span className="text-muted-foreground shrink-0">&gt;</span>
                    <span className="max-w-[120px] truncate text-xs text-muted-foreground">{communityId}</span>
                  </span>
                ) : null}
              </div>

              <div className={cn(
                // The card's "⋯" keeps its own 32/40px target.
                "flex max-w-full shrink-0 flex-wrap items-center justify-end gap-2 ml-auto [&_button:not([data-card-menu])]:size-9 sm:gap-1 sm:[&_button:not([data-card-menu])]:size-6",
                !showsAccountBadge && "sm:ml-0",
                // A phone's 44px targets on the avatar's and the name's 36px line, all on one centre.
                inlineHeaderActions && !showsAccountBadge && "max-sm:gap-0 max-sm:pointer-coarse:-my-1",
              )}>
                {threadBadge && <span className="mr-0.5 inline-flex">{threadBadge}</span>}
                {isSaving && (
                  <Loader2 className="size-4 animate-spin text-muted-foreground" />
                )}
                {statusSlot}
                {headerActions}
              </div>
            </div>
          )}

          {/* The version tabs, when the card has them, name every account and its standing
              (All first, then each account), so the shared-copy box gives way. */}
          {isMultiAccount && !versionsBanner && (
            <MultiAccountCopyBanner
              accountCount={deliveryAccountCount}
              customizedCount={customizedAccountCount}
              disabled={isProcessing || isDisabled}
              onEdit={onManageDelivery}
              title={deliveryContextTitle}
              description={deliveryContextDescription}
            />
          )}

          {versionsBanner}

          {bodyNotice}

          {onShareWithFollowersChange && communityId ? (
            <label
              className={cn(
                "flex items-center gap-2 text-xs text-muted-foreground select-none -mt-1",
                isProcessing ? "cursor-not-allowed opacity-50" : "cursor-pointer",
              )}
              onClick={(e) => e.stopPropagation()}
            >
              <input
                type="checkbox"
                checked={shareWithFollowers}
                disabled={isProcessing}
                onChange={(e) => onShareWithFollowersChange(e.target.checked)}
                className="size-3.5 rounded border-border accent-spot-text cursor-pointer disabled:cursor-not-allowed"
              />
              {intl.formatMessage({
                id: "posts.card.share_with_followers",
                defaultMessage: "Also share with followers (cross-post to profile)",
              })}
            </label>
          ) : null}

          {isThread ? (
            <div className="pt-1">{threadSlot}</div>
          ) : networkBody ? (
            // A list's preview caps the media's height; elsewhere the network's own size.
            maybeCapped(
              <NetworkPostCard
                hideAuthor
                hideEngagement
                post={{
                  platform: networkBody,
                  author: { name: nameShown, handle: displayName, avatarUrl: displayAvatar, verified: verifiedType ?? null },
                  parts: [{ content, media: readMedia ?? [] }],
                  postType: readPostType,
                  postTypeLabel: readPostType ? postTypeLabel(intl, networkBody, readPostType) : null,
                  settings: cardSettings,
                  // No like/comment/share row on the user's own post: only the composer's preview has it.
                  stats: null,
                  // The host's gallery holds the media: a link card only where it has none.
                  link: !readMedia && mediaGallery ? null : undefined,
                  // An unsent post previews as "now"; a sent one has its date in the host's header.
                  time: networkReading && unsent ? intl.formatMessage({ id: "network_card.time_now", defaultMessage: "now" }) : null,
                }}
                firstText={networkReading ? undefined : singleBody}
                titleField={titleField}
                onOpen={networkReading && canEditBody ? (field) => { openOnRef.current = field; setBodyEditing(true) } : undefined}
                firstMedia={readMedia ? undefined : mediaGallery ? <div className="mt-3">{mediaGallery}</div> : null}
                carouselEdit={readMedia ? cardMediaEdit : undefined}
              />
            )
          ) : (
            singleBody
          )}

          {!networkBody && mediaGallery}

          {belowBody}

          <ContentCardFooter
            content={content}
            platform={counterPlatform ?? platform}
            charLimit={charLimit}
            // A slot with no thread meta (an account's own one post) counts as one post.
            isThread={isThread && !!threadMeta}
            threadTotalChars={threadTotalChars}
            createdAt={createdAt}
            createdLabel={createdLabel}
            isProcessing={isProcessing}
            footerActions={footerActions}
            quickBar={quickBar}
            trailingFooterActions={trailingFooterActions}
            isGhost={isGhost}
            onGhostChange={onGhostChange}
            ghostDisabledReason={ghostDisabledReason}
            showCopy={!preview}
          />
        </div>
      </CardContent>
    </Card>
  )
}
