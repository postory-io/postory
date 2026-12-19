import type { IntlShape } from "react-intl"

import { postLabel } from "@/components/chat/attachments/ChatPostsContext"
import type { AiImageWhereOption } from "@/components/media/AiImageSettings"
import type { ImageTurnTarget, SessionPost } from "@/types/session"

/** The "Where" values: the server's rule, the chat alone, or a board post's id. */
export const WHERE_AUTO = "auto"
export const WHERE_CHAT = "chat"

/** A post's words under its "Post N": short enough for its segment at any width (the track never wraps a hint). */
const HINT_MAX = 18

function hintWords(words: string): string {
  return words.length > HINT_MAX ? `${words.slice(0, HINT_MAX).trimEnd()}…` : words
}

/** The selection as a list: one id, the ticked ids, or none. */
function selectedList(selected: string | readonly string[] | null | undefined): readonly string[] {
  if (!selected) return []
  return typeof selected === "string" ? [selected] : selected
}

/**
 * Where a chat's image goes by default: the one selected post, the only post, else the chat;
 * several selected, the chat too.
 */
export function defaultImageTarget(posts: SessionPost[], selected: string | readonly string[] | null | undefined): ImageTurnTarget {
  const onBoard = selectedList(selected).filter((id) => posts.some((post) => post.id === id))
  if (onBoard.length === 1) return { kind: "post", postId: onBoard[0] }
  if (onBoard.length === 0 && posts.length === 1) return { kind: "post", postId: posts[0].id }
  return { kind: "chat" }
}

/** A chosen target while it is still possible (its post on the board), else null (the rule). */
export function liveTarget(target: ImageTurnTarget | null, posts: SessionPost[]): ImageTurnTarget | null {
  if (target?.kind === "post" && !posts.some((post) => post.id === target.postId)) return null
  return target
}

export function whereValue(target: ImageTurnTarget | null): string {
  if (!target) return WHERE_AUTO
  return target.kind === "post" ? target.postId : WHERE_CHAT
}

export function whereTarget(value: string): ImageTurnTarget | null {
  if (value === WHERE_AUTO) return null
  return value === WHERE_CHAT ? { kind: "chat" } : { kind: "post", postId: value }
}

/** "Post 2" / "Chat only": a target in a word or two. */
export function whereShort(target: ImageTurnTarget, posts: SessionPost[], intl: IntlShape): string {
  const n = target.kind === "post" ? posts.findIndex((post) => post.id === target.postId) + 1 : 0
  return n > 0
    ? intl.formatMessage({ id: "ai_image.where_post_n", defaultMessage: "Post {n}" }, { n })
    : intl.formatMessage({ id: "ai_image.where_chat", defaultMessage: "Chat only" })
}

/**
 * The "Where" choices: (with `auto`) the chat's rule — the post the message names,
 * else what `defaultImageTarget` picks, shown under it — then each board post (its
 * first words under it), then the chat alone.
 */
export function whereOptions(posts: SessionPost[], selected: string | readonly string[] | null | undefined, intl: IntlShape, auto: boolean): AiImageWhereOption[] {
  const options: AiImageWhereOption[] = []
  if (auto) {
    // What Auto does now, in words: "Post 2", or that with no post (or several) selected it stays in the chat.
    const now = defaultImageTarget(posts, selected)
    const several = selectedList(selected).length > 1
    options.push({
      value: WHERE_AUTO,
      label: intl.formatMessage({ id: "ai_image.where_auto", defaultMessage: "Auto" }),
      hint: now.kind === "post"
        ? whereShort(now, posts, intl)
        : several
          ? intl.formatMessage({ id: "ai_image.where_auto_several", defaultMessage: "Several selected, stays in chat" })
          : intl.formatMessage({ id: "ai_image.where_auto_chat", defaultMessage: "None selected, stays in chat" }),
    })
  }
  posts.forEach((post, index) => {
    const { number, words } = postLabel(post, index)
    options.push({
      value: post.id,
      label: intl.formatMessage({ id: "ai_image.where_post_n", defaultMessage: "Post {n}" }, { n: number }),
      hint: hintWords(words),
    })
  })
  options.push({ value: WHERE_CHAT, label: intl.formatMessage({ id: "ai_image.where_chat", defaultMessage: "Chat only" }) })
  return options
}
