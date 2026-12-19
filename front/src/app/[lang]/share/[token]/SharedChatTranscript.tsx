"use client"

import { memo, useCallback, useMemo, useSyncExternalStore } from "react"
import { Globe } from "lucide-react"
import { MessageList } from "@/components/chat/MessageList"
import { cn } from "@/lib/utils"
import type { ChatMessage } from "@/types/session"
import type { SharedChat, SharedChatMessage } from "@/services/chatShareLinks"
import { SharedChatActions } from "./SharedChatActions"
import { SharedMediaRow } from "./SharedChatMedia"
import { sharedRefs, toChatMessages } from "./sharedChatMessages"

const subscribeNever = () => () => {}

/** A page or a selection the author sent from Chrome: its title, site and words, with no link (it may be private). */
function SharedPage({ page }: { page: NonNullable<SharedChatMessage["page"]> }) {
  return (
    <div data-testid="shared-chat-page" className="ml-auto flex w-fit max-w-full flex-col gap-2 rounded-xl border border-line2 bg-card px-3.5 py-2.5">
      <div className="flex min-w-0 items-start gap-2.5 text-sm">
        <Globe aria-hidden className="mt-0.5 size-4 shrink-0 text-dim" />
        <span className="flex min-w-0 flex-col">
          {page.title && <span className="truncate font-medium text-ink">{page.title}</span>}
          <span className="truncate text-dim">{page.host}</span>
        </span>
      </div>
      {page.text && (
        <blockquote className="m-0 max-h-40 overflow-y-auto whitespace-pre-wrap border-l-2 border-line2 pl-3 text-sm text-ink [overflow-wrap:anywhere]">
          {page.text}
        </blockquote>
      )}
    </div>
  )
}

/** The conversation as Postory's own chat draws it, with nothing to press that changes it. */
export const SharedChatTranscript = memo(function SharedChatTranscript({ chat, onOpenMedia, onOpenPost }: {
  chat: SharedChat
  onOpenMedia: (url: string) => void
  onOpenPost: (number: number) => void
}) {
  const messages = useMemo(() => toChatMessages(chat.messages), [chat])
  const refs = useMemo(() => sharedRefs(chat.messages), [chat])
  // The server drew the times in its own zone, and React keeps them as they came: drawn again in the reader's.
  const inBrowser = useSyncExternalStore(subscribeNever, () => true, () => false)

  const renderUserMedia = useCallback((_message: ChatMessage, index: number) => {
    const { media, page, documents } = chat.messages[index]
    if (media.length === 0 && !page) return null
    return (
      <div className={cn("flex flex-col gap-2", documents.length > 0 && "mb-2")}>
        <SharedMediaRow media={media} end onOpen={onOpenMedia} />
        {page && <SharedPage page={page} />}
      </div>
    )
  }, [chat, onOpenMedia])

  const renderExtras = useCallback((_message: ChatMessage, index: number) => {
    const { media, actions } = chat.messages[index]
    return (
      <>
        <SharedMediaRow media={media} onOpen={onOpenMedia} />
        <SharedChatActions actions={actions} onOpenPost={onOpenPost} />
      </>
    )
  }, [chat, onOpenMedia, onOpenPost])

  return (
    <MessageList
      key={inBrowser ? "browser" : "server"}
      messages={messages}
      mediaRefs={refs}
      renderUserMedia={renderUserMedia}
      renderMessageExtras={renderExtras}
      emptyText={null}
      shared
    />
  )
})
