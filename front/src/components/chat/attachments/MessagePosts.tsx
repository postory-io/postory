"use client"

import type { PostPreview, SentPost } from "@/types/attachedPost"
import { AttachedPostTile } from "./AttachedPostTile"
import { useChatPosts } from "./ChatPostsContext"

/**
 * The saved posts a user message brought, right-aligned above its words beside its photos. A click brings the post's
 * board card into view; with no card there now (removed, or the message still going out) it opens the post.
 */
export function MessagePosts({ posts }: { posts: readonly (PostPreview & Partial<Pick<SentPost, "board_post_id">>)[] }) {
  const board = useChatPosts()
  return (
    <ul role="list" data-testid="message-posts" className="flex flex-wrap justify-end gap-2">
      {posts.map((post) => {
        const card = board?.posts.find((p) => p.id === post.board_post_id || p.savedDraftId === post.id)
        return (
          <AttachedPostTile
            key={post.id}
            post={post}
            className="sm:size-20"
            onShow={card && board?.showPost ? () => board.showPost?.(card.id, true) : undefined}
          />
        )
      })}
    </ul>
  )
}
