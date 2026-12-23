"use client"

import Link from "next/link"
import { useIntl } from "react-intl"
import { SESSION_BASE } from "@/components/studio/agentRoutes"
import { postsListPostUrl } from "@/lib/postsListUrl"
import type { MediaImpact } from "@/services/mediaLibrary"
import { formatBytes } from "./useMediaLibrary"

/** How many posts, and how many chats, the summary names before "+N more". */
const NAMED = 5

const LINK = "underline decoration-line2 underline-offset-2 hover:decoration-current [overflow-wrap:anywhere]"

export function ImpactSummary({ impact }: { impact: MediaImpact }) {
  const intl = useIntl()
  const more = (count: number) => count > 0 && <p className="text-dim">{intl.formatMessage(
    { id: "media_storage.more", defaultMessage: "+{count} more" }, { count },
  )}</p>
  return <div className="space-y-1 text-sm" data-testid="media-impact">
    <p>{intl.formatMessage({ id: "media_storage.release_bytes", defaultMessage: "Space to free: {bytes}" },
      { bytes: formatBytes(intl, impact.bytes) })}</p>
    {impact.posts.slice(0, NAMED).map(post => <p key={post.id}>{intl.formatMessage(
      { id: "media_storage.affected_post", defaultMessage: "Post: {post}" },
      { post: <Link className={LINK} href={postsListPostUrl(post.id)}>{post.title || intl.formatMessage({ id: "media_storage.post_no_text", defaultMessage: "Post without text" })}</Link> },
    )}</p>)}
    {more(impact.posts.length - NAMED)}
    {impact.chats.slice(0, NAMED).map(chat => <p key={chat.id}>{intl.formatMessage(
      { id: "media_storage.affected_chat", defaultMessage: "Chat: {chat}" },
      { chat: <Link className={LINK} href={`${SESSION_BASE}/${chat.id}`}>
        {chat.title || intl.formatMessage({ id: "studio.rail.untitled", defaultMessage: "Untitled chat" })}
      </Link> },
    )}</p>)}
    {more(impact.chats.length - NAMED)}
    {impact.elements?.slice(0, NAMED).map(item => <p key={item.id}>{intl.formatMessage(
      { id: "media_storage.affected_element", defaultMessage: "Elements: {item}" },
      { item: <Link className={LINK} href={`/settings/elements?edit=${item.id}`}>{item.name}</Link> },
    )}</p>)}
    {more((impact.elements?.length ?? 0) - NAMED)}
    {impact.skills?.slice(0, NAMED).map(skill => <p key={skill.id}>{intl.formatMessage(
      { id: "media_storage.affected_skill", defaultMessage: "Skill cover: {skill}" },
      { skill: <Link className={LINK} href={`/settings/skills?edit=${skill.id}`}>{skill.name}</Link> },
    )}</p>)}
    {more((impact.skills?.length ?? 0) - NAMED)}
  </div>
}
