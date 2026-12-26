"use client"

import Link from "next/link"
import { useRouter } from "next/navigation"
import { Clock } from "lucide-react"
import { useIntl, type IntlShape } from "react-intl"

import { PlatformAvatar } from "@/components/ui/platform-avatar"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { RiImageAiLine, RiVideoAiLine } from "@/components/ui/reactIconsSubset"
import { Hint } from "@/components/ui/tooltip"
import { postsListPostUrl, type PostsListStatus } from "@/lib/postsListUrl"
import { cn } from "@/lib/utils"
import type { MediaAsset, MediaAssetPost } from "@/services/mediaLibrary"

/** "Deletes Dec 22": when the cleanup deletes a file that came with a post or chat.
 * "Deletes soon" once that day is past (a shortened retention) or under an hour away. */
export function deletesOn(intl: IntlShape, iso: string): string {
  const when = new Date(iso)
  if (when.getTime() - Date.now() < 60 * 60 * 1000) {
    return intl.formatMessage({ id: "media_library.deletes_soon", defaultMessage: "Deletes soon" })
  }
  const sameYear = when.getFullYear() === new Date().getFullYear()
  return intl.formatMessage(
    { id: "media_library.deletes_on", defaultMessage: "Deletes {date}" },
    { date: intl.formatDate(when, { month: "short", day: "numeric", ...(!sameYear && { year: "numeric" }) }) },
  )
}

/** The posts list tab a post opens on. */
function tabOf(post: MediaAssetPost): PostsListStatus | undefined {
  return post.status === "other" ? undefined : post.status === "draft" ? "drafts" : post.status
}

export function postStatusLabel(intl: IntlShape, status: MediaAssetPost["status"]): string {
  return intl.formatMessage(
    { id: "media_library.post_status", defaultMessage: "{status, select, draft {Draft} scheduled {Scheduled} published {Published} other {Post}}" },
    { status },
  )
}

/** "AI-generated · Nano Banana 3": the AI chip's hint and the preview's source. */
export function aiMadeBy(intl: IntlShape, asset: Pick<MediaAsset, "ai">): string {
  return asset.ai
    ? intl.formatMessage({ id: "media_library.ai_made_by", defaultMessage: "AI-generated · {model}" }, { model: asset.ai.model_name })
    : intl.formatMessage({ id: "media_library.ai_generated", defaultMessage: "AI-generated" })
}

/** One post a file is on: its account, first words, status and date, opening it in the posts list. */
export function PostRow({ post }: { post: MediaAssetPost }) {
  const intl = useIntl()
  const account = post.accounts[0]
  const when = post.date ? intl.formatDate(post.date, { month: "short", day: "numeric" }) : null
  return (
    <Link href={postsListPostUrl(post.id, tabOf(post))} data-testid="media-tile-post-link"
      className="flex min-w-0 items-center gap-2.5 rounded-lg px-2 py-1.5 pointer-coarse:py-2.5 outline-none hover:bg-muted focus-visible:bg-muted">
      {account
        ? <PlatformAvatar platform={account.platform} avatarUrl={account.avatar_url} username={account.username}
          displayName={account.display_name} size={28} />
        : <span aria-hidden className="size-7 shrink-0 rounded-full bg-muted" />}
      <span className="min-w-0 flex-1">
        <span className="block truncate text-[13px] leading-5">
          {post.excerpt || intl.formatMessage({ id: "media_library.post_no_text", defaultMessage: "No text" })}
        </span>
        <span className="block truncate text-xs text-dim">
          {postStatusLabel(intl, post.status)}{when && ` · ${when}`}
          {post.accounts.length > 1 && ` · ${intl.formatMessage(
            { id: "media_library.post_accounts", defaultMessage: "{count} accounts" }, { count: post.accounts.length },
          )}`}
        </span>
      </span>
    </Link>
  )
}

const stop = { onClick: (e: { stopPropagation: () => void }) => e.stopPropagation(), onPointerDown: (e: { stopPropagation: () => void }) => e.stopPropagation() }

/**
 * A tile's foot chip: "AI · in 1 post" and a clock when the cleanup will delete it.
 * "AI" names its model on hover, focus or a tap ("AI-generated · Nano Banana 3").
 * "in N posts" opens the one post (the posts list, on its tab) or lists them;
 * it never toggles the tile nor starts a drag. `linked` false (the picker): text only.
 */
export function MediaTileChip({ asset, linked, className }: { asset: MediaAsset; linked: boolean; className?: string }) {
  const intl = useIntl()
  const router = useRouter()
  const ai = asset.source === "ai" || !!asset.ai
  const count = asset.used_in_posts
  const posts = asset.posts ?? []
  if (!ai && count === 0 && !asset.auto_delete_at) return null
  const usedLabel = intl.formatMessage(
    { id: "media_library.used_in", defaultMessage: "{count, plural, one {in # post} other {in # posts}}" },
    { count },
  )
  const part = "flex items-center gap-1"
  const used = count > 0 && (!linked || posts.length === 0 ? (
    <span className={part} data-testid="media-tile-used">{usedLabel}</span>
  ) : posts.length === 1 && count === 1 ? (
    <button type="button" data-testid="media-tile-used" draggable={false} {...stop}
      onClick={(event) => { event.stopPropagation(); router.push(postsListPostUrl(posts[0].id, tabOf(posts[0]))) }}
      className="tap-target rounded-sm underline-offset-2 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-white/80"
      aria-label={intl.formatMessage({ id: "media_library.open_post", defaultMessage: "Open the post with {name}" }, { name: asset.file_name })}>
      {usedLabel}
    </button>
  ) : (
    <Popover>
      <PopoverTrigger asChild>
        <button type="button" data-testid="media-tile-used" draggable={false} {...stop}
          className="tap-target rounded-sm underline-offset-2 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-white/80"
          aria-label={intl.formatMessage({ id: "media_library.show_posts", defaultMessage: "Posts with {name}" }, { name: asset.file_name })}>
          {usedLabel}
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" collisionPadding={16} className="w-[min(20rem,calc(100vw-2rem))] p-1.5" data-testid="media-tile-posts">
        <p className="px-2 pt-1 pb-1.5 text-xs font-medium text-dim">{usedLabel}</p>
        <div className="max-h-72 overflow-y-auto">
          {posts.map((post) => <PostRow key={post.id} post={post} />)}
        </div>
        {count > posts.length && (
          <p className="px-2 pt-1.5 pb-1 text-xs text-dim">
            {intl.formatMessage({ id: "media_library.more_posts", defaultMessage: "and {count} more" }, { count: count - posts.length })}
          </p>
        )}
      </PopoverContent>
    </Popover>
  ))
  const deletes = asset.auto_delete_at ? deletesOn(intl, asset.auto_delete_at) : null
  return (
    <span data-testid="media-tile-chip" draggable={false} onDragStart={(event) => event.preventDefault()}
      className={cn("flex h-6 max-w-full items-center gap-1.5 rounded-md bg-black/60 px-1.5 text-xs font-semibold whitespace-nowrap text-white backdrop-blur-sm", className)}>
      {ai && <Hint content={aiMadeBy(intl, asset)} tapToOpen>
        <span tabIndex={0} role="img" aria-label={aiMadeBy(intl, asset)} data-testid="media-tile-ai" {...stop}
          className={cn(part, "rounded-sm outline-none focus-visible:ring-2 focus-visible:ring-white/80")}>
          {asset.media_type === "video"
            ? <RiVideoAiLine className="size-3.5 shrink-0 text-spot" aria-hidden />
            : <RiImageAiLine className="size-3.5 shrink-0 text-spot" aria-hidden />}
          {intl.formatMessage({ id: "media_library.ai_label", defaultMessage: "AI" })}
        </span>
      </Hint>}
      {ai && used && <span aria-hidden className="text-white/60">·</span>}
      {used}
      {deletes && <Hint content={deletes} tapToOpen>
        <span tabIndex={0} role="img" aria-label={deletes} data-testid="media-tile-deletes" {...stop}
          className={cn("flex items-center text-white/65 outline-none focus-visible:ring-2 focus-visible:ring-white/80 rounded-sm", (ai || used) && "border-l border-white/25 pl-1.5")}>
          <Clock className="size-3" aria-hidden />
        </span>
      </Hint>}
    </span>
  )
}
