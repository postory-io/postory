"use client"

import { MessageSquare, Plus } from "lucide-react"
import { useIntl } from "react-intl"

import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { formatTimeAgo } from "@/components/ui/time-ago"
import type { PostChat } from "@/types/attachedPost"

const ROW = "flex min-h-11 w-full min-w-0 cursor-pointer items-center gap-2.5 rounded-[10px] px-2.5 py-2 text-left text-sm text-ink hover:bg-mass focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"

/** Which chat a post opens in: every chat whose board holds it, the last used first, or a new one. Closed while `chats` is null. */
export function OpenInChatDialog({ chats, onOpenChange, onChoose }: {
  chats: readonly PostChat[] | null
  onOpenChange: (open: boolean) => void
  /** The chat's id; null for a new chat. */
  onChoose: (chatId: string | null) => void
}) {
  const intl = useIntl()
  const { formatMessage } = intl
  return (
    <Dialog open={chats !== null} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md" data-testid="open-in-chat-dialog">
        <DialogHeader>
          <DialogTitle>{formatMessage({ id: "posts.open_in_chat.title", defaultMessage: "Open in chat" })}</DialogTitle>
          <DialogDescription>
            {formatMessage({ id: "posts.open_in_chat.body", defaultMessage: "You already worked on this post in a chat. Go on there or start a new one." })}
          </DialogDescription>
        </DialogHeader>
        <div className="-mx-2.5 min-w-0">
          <ul role="list" className="max-h-72 overflow-y-auto overflow-x-hidden">
            {(chats ?? []).map((chat) => (
              <li key={chat.id}>
                <button type="button" className={ROW} data-testid="open-in-chat-existing" onClick={() => onChoose(chat.id)}>
                  <MessageSquare className="size-4 shrink-0 text-dim" aria-hidden />
                  <span className="min-w-0 flex-1 truncate">
                    {chat.name?.trim() || formatMessage({ id: "posts.open_in_chat.untitled", defaultMessage: "Untitled chat" })}
                  </span>
                  <span className="shrink-0 text-xs tabular-nums text-faint">{formatTimeAgo(chat.updated_at, intl)}</span>
                </button>
              </li>
            ))}
          </ul>
          <div className="mt-1.5 border-t border-line2 pt-1.5">
            <button type="button" className={ROW} data-testid="open-in-chat-new" onClick={() => onChoose(null)}>
              <Plus className="size-4 shrink-0 text-dim" aria-hidden />
              {formatMessage({ id: "posts.open_in_chat.new_chat", defaultMessage: "New chat" })}
            </button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}
