"use client"

import { useEffect, useRef, useState, type MouseEvent } from "react"
import Link from "next/link"
import { useRouter } from "next/navigation"
import { Loader2 } from "lucide-react"
import { useIntl } from "react-intl"
import { Button } from "@/components/ui/button"
import { useAuth } from "@/hooks/useAuth"
import { cn } from "@/lib/utils"

/** Where a reader starts a chat of their own: a guest signs up first, a user goes to their chats. */
export const GUEST_START_PATH = "/register?ref=shared_chat"
export const USER_START_PATH = "/app"

export type StartViewer = "guest" | "user"

/**
 * "Start your own chat", the public page's one action. Who reads is not known until the login is read:
 * a click before then waits for it, so it never goes to the wrong page.
 */
export function StartOwnChatButton({ onStart, className }: {
  /** The reader goes on to their own chat. */
  onStart?: (viewer: StartViewer) => void
  className?: string
}) {
  const intl = useIntl()
  const router = useRouter()
  const { isAuthenticated, isLoading } = useAuth()
  const [waiting, setWaiting] = useState(false)
  const gone = useRef(false)
  const viewer: StartViewer = isAuthenticated ? "user" : "guest"
  const href = isAuthenticated ? USER_START_PATH : GUEST_START_PATH
  const label = intl.formatMessage({ id: "shared_chat.start", defaultMessage: "Start your own chat" })

  useEffect(() => {
    if (!waiting || isLoading || gone.current) return
    gone.current = true
    onStart?.(viewer)
    router.push(href)
  }, [waiting, isLoading, viewer, href, onStart, router])

  const onClick = (event: MouseEvent) => {
    if (!isLoading) {
      onStart?.(viewer)
      return
    }
    event.preventDefault()
    setWaiting(true)
  }

  return (
    <Button asChild variant="accent" className={cn("h-11", className)}>
      <Link href={href} prefetch={false} onClick={onClick} aria-busy={waiting || undefined} data-testid="shared-chat-start">
        {waiting && <Loader2 className="animate-spin" aria-hidden />}
        {label}
      </Link>
    </Button>
  )
}

/** The panel in the composer's place: nothing here can be written to, so it invites to a chat of one's own. */
export function StartOwnChatPanel({ onStart }: { onStart?: (viewer: StartViewer) => void }) {
  const intl = useIntl()
  return (
    <div className="flex flex-col gap-2.5 rounded-2xl border border-line2 bg-card p-3 shadow-glass sm:flex-row sm:items-center sm:justify-between sm:gap-4 sm:pl-5">
      <p className="text-pretty text-center text-[15px] font-medium text-ink sm:text-left sm:text-base">
        {intl.formatMessage({
          id: "shared_chat.invite",
          defaultMessage: "Make posts, images and videos with AI",
        })}
      </p>
      <StartOwnChatButton onStart={onStart} className="w-full sm:w-auto" />
    </div>
  )
}
