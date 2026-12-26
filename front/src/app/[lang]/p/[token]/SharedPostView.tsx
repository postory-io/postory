"use client"

import { useLayoutEffect, useState } from "react"
import Link from "next/link"
import { useIntl } from "react-intl"
import { Logo } from "@/components/Logo"
import { ThreadPreview, type ThreadPreviewPart } from "@/components/post/ThreadPreview"
import { NetworkPostCard } from "@/components/post/network-card/NetworkPostCard"
import { accountAuthor } from "@/components/post/network-card/oneAccount"
import { CardReadOnly } from "@/components/post/network-card/readOnly"
import { isCardPlatform } from "@/components/post/network-card/types"
import { postTypeLabel } from "@/components/post/postTypeIssues"
import { PlatformAvatar } from "@/components/ui/platform-avatar"
import { atHandle } from "@/lib/platformNames"
import { learnYouTubeData } from "@/lib/analyticsYouTubeData"
import { cn } from "@/lib/utils"
import { mediaKindOf } from "@/lib/mediaTypes"
import type { SharedAccount, SharedPostPreview } from "@/services/postShareLinks"
import type { PostMedia } from "@/types/post"

/** One medium of a public snapshot: `/p/`'s, or `/r/`'s, whose deleted file is `available: false` with no url. */
interface PreviewMedia {
  url?: string | null
  available?: boolean
  media_type: string
  mime_type: string
  width?: number | null
  height?: number | null
  duration_seconds?: number | null
}

/** How the network draws the post; a review made before these were kept has none. */
type PreviewLook = Partial<Pick<SharedAccount, "handle_prefix" | "post_type" | "settings" | "cover_url">>

/** One account's version as the public pages (`/p/`, `/r/`, `/share/`) read it. */
export interface PreviewAccount extends PreviewLook {
  platform?: string | null
  handle?: string | null
  display_name?: string | null
  avatar_url?: string | null
  verified_type?: string | null
  parts: { kind: "thread" | "finisher" | "comment"; text: string; media: PreviewMedia[] }[]
}

/** The public API's part media as the read-only gallery takes it; a file no longer there is left out. */
function toPreviewPart(part: PreviewAccount["parts"][number]): ThreadPreviewPart {
  const shown = part.media.filter((m): m is PreviewMedia & { url: string } => m.available !== false && !!m.url)
  return {
    content: part.text,
    kind: part.kind,
    media: shown.map((m, index): PostMedia => ({
      id: `${index}`,
      publicUrl: m.url,
      mediaType: mediaKindOf(m.media_type, m.mime_type),
      mimeType: m.mime_type,
      fileSize: 0,
      fileName: "",
      status: "uploaded",
      position: index,
      uploadedAt: null,
      expiresAt: null,
      width: m.width ?? undefined,
      height: m.height ?? undefined,
      durationSeconds: m.duration_seconds ?? undefined,
    })),
  }
}

/** The settings the card draws, by the names it reads: a link is its site alone, a file's id never comes. */
function cardSettings({ settings }: PreviewAccount): Record<string, unknown> | null {
  if (!settings) return null
  const link = settings.link_domain ? `https://${settings.link_domain}` : undefined
  return { ...settings, link, offer_redeem_url: link }
}

/** An account's one name on the public pages. */
export function previewAccountName(account: PreviewAccount): string {
  return atHandle(account.handle, account.platform, account.display_name, account.handle_prefix)
}

/**
 * One account's version, as its network shows it, its first comment under it:
 * the network's own card, the one the composer previewed and the calendar's peek
 * draws, so a client reads the post the owner saw. A draft with no account yet
 * has no network: our own thread drawing.
 */
export function AccountVersion({ account }: { account: PreviewAccount }) {
  const intl = useIntl()
  if (isCardPlatform(account.platform)) {
    const type = account.post_type
    const postType = type
      ? { id: type.kind, label: type.label, caption: type.caption, comments: type.comments, frame: type.frame, image_aspect: type.image_aspect }
      : null
    return (
      <CardReadOnly>
        <NetworkPostCard
          hideEngagement
          post={{
            platform: account.platform,
            author: accountAuthor({
              platform_username: account.handle,
              platform_display_name: account.display_name,
              platform_avatar_url: account.avatar_url,
              verified_type: account.verified_type,
            }),
            parts: account.parts.map(toPreviewPart),
            stats: null,
            time: null,
            // `/api/link-preview` needs a login: a guest's read of it is a 401.
            link: null,
            postType,
            postTypeLabel: postType && postTypeLabel(intl, account.platform, postType),
            settings: cardSettings(account),
            coverUrl: account.cover_url,
          }}
        />
      </CardReadOnly>
    )
  }
  const thread = account.parts.filter((p) => p.kind !== "comment").map(toPreviewPart)
  const comment = account.parts.filter((p) => p.kind === "comment").map(toPreviewPart)
  const who = {
    platform: account.platform,
    userName: account.handle,
    userAvatarUrl: account.avatar_url,
    verifiedType: account.verified_type,
  }
  return (
    <div className="space-y-5">
      <ThreadPreview parts={thread} alwaysExpanded density="full" {...who} />
      {comment.length > 0 && (
        <section>
          <h2 className="mb-2 text-[11px] text-muted-foreground">
            {intl.formatMessage({ id: "shared_post.first_comment", defaultMessage: "First comment" })}
          </h2>
          <ThreadPreview parts={comment} alwaysExpanded density="full" {...who} />
        </section>
      )}
    </div>
  )
}

/** One tab per account (none for one): the choice of which version to read. */
export function AccountTabs({
  accounts,
  active,
  onSelect,
  className,
  tabClassName,
}: {
  accounts: PreviewAccount[]
  active: number
  onSelect: (index: number) => void
  className?: string
  /** Each tab's own classes (the review page's 44px phone target). */
  tabClassName?: string
}) {
  const intl = useIntl()
  if (accounts.length < 2) return null
  const fallback = intl.formatMessage({ id: "shared_post.post_tab", defaultMessage: "Post" })
  return (
    <div
      role="tablist"
      aria-label={intl.formatMessage({ id: "shared_post.accounts_label", defaultMessage: "Channels" })}
      className={cn("flex flex-wrap gap-1.5", className)}
    >
      {accounts.map((account, index) => (
        <button
          key={index}
          type="button"
          role="tab"
          aria-selected={index === active}
          onClick={() => onSelect(index)}
          className={cn(
            "inline-flex min-w-0 max-w-full items-center gap-2 rounded-lg border px-2.5 py-1.5 text-sm transition-colors pointer-coarse:min-h-11",
            index === active
              ? "border-foreground bg-panel text-foreground"
              : "border-line2 text-muted-foreground hover:border-foreground hover:text-foreground",
            tabClassName,
          )}
        >
          <PlatformAvatar
            platform={account.platform ?? null}
            avatarUrl={account.avatar_url ?? null}
            username={account.handle ?? null}
            displayName={account.display_name ?? null}
            size={20}
            className="size-5"
          />
          <span className="truncate">{previewAccountName(account) || fallback}</span>
        </button>
      ))}
    </div>
  )
}

/** A shared post, read-only: one tab per account with that account's version. */
export function SharedPostView({ preview }: { preview: SharedPostPreview }) {
  const intl = useIntl()
  const [active, setActive] = useState(0)
  const accounts = preview.accounts
  const current = accounts[Math.min(active, accounts.length - 1)]
  // The server read these, not the API client: their YouTube names stay out of product analytics too,
  // known before the recorder is told of the drawing.
  useLayoutEffect(() => learnYouTubeData(accounts), [accounts])

  return (
    <main className="min-h-dvh bg-background px-4 py-8 sm:py-12">
      <div className="mx-auto max-w-xl">
        <header className="flex items-center justify-between gap-3">
          <Logo />
          <span className="text-[11px] text-muted-foreground">
            {intl.formatMessage({ id: "shared_post.badge", defaultMessage: "Post preview" })}
          </span>
        </header>

        <AccountTabs accounts={accounts} active={active} onSelect={setActive} className="mt-8" />

        <div role={accounts.length > 1 ? "tabpanel" : undefined} className="mt-6 rounded-2xl border border-line2 bg-panel p-4 sm:p-6">
          {current && <AccountVersion key={active} account={current} />}
        </div>

        <footer className="mt-8 text-center text-xs text-muted-foreground">
          {intl.formatMessage(
            { id: "shared_post.footer", defaultMessage: "Shared from <link>Postory</link>. Only people with the link can see it." },
            {
              link: (chunks) => (
                <Link href="/" className="text-spot-text hover:underline">
                  {chunks}
                </Link>
              ),
            },
          )}
        </footer>
      </div>
    </main>
  )
}
