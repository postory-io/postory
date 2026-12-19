"use client"

import { useState } from "react"
import { useIntl } from "react-intl"
import { AccountTabs, AccountVersion } from "@/app/[lang]/p/[token]/SharedPostView"
import { isCardPlatform } from "@/components/post/network-card/types"
import { cn } from "@/lib/utils"
import type { SharedChatPost } from "@/services/chatShareLinks"

/** Where a post stands on the page: an action row's "Post 2" goes there. */
export const postAnchor = (number: number): string => `shared-post-${number}`

/** One post of the chat, each account's version as its network shows it. */
function SharedPost({ post }: { post: SharedChatPost }) {
  const intl = useIntl()
  const [active, setActive] = useState(0)
  const several = post.accounts.length > 1
  const current = post.accounts[active]
  return (
    <section aria-labelledby={postAnchor(post.number)} data-testid="shared-chat-post">
      {/* Focused when an action row opens it; clear of the bars pinned above it. */}
      <h3 id={postAnchor(post.number)} tabIndex={-1} className="mb-2.5 scroll-mt-32 text-sm font-semibold text-ink outline-none lg:scroll-mt-5">
        {intl.formatMessage({ id: "shared_chat.post_n", defaultMessage: "Post {number}" }, { number: post.number })}
      </h3>
      <AccountTabs accounts={post.accounts} active={active} onSelect={setActive} className="mb-3" tabClassName="max-lg:min-h-11" />
      <div role={several ? "tabpanel" : undefined} className={cn(
          "rounded-2xl border border-line2 bg-card",
          isCardPlatform(current?.platform) ? "p-1.5" : "p-4",
          // A post for no account yet: no avatar to show, so no column kept for one.
          !current?.handle && !current?.avatar_url && "[&_[data-part-kind]>div:first-child]:hidden",
        )}>
        {current && <AccountVersion key={active} account={current} />}
      </div>
    </section>
  )
}

export function SharedChatPosts({ posts }: { posts: SharedChatPost[] }) {
  return (
    <div className="ph-no-capture flex flex-col gap-8">
      {posts.map((post) => <SharedPost key={post.number} post={post} />)}
    </div>
  )
}
