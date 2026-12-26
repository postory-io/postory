"use client"

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react"
import Link from "next/link"
import { Globe } from "lucide-react"
import analytics from "@/lib/analytics"
import { useIntl } from "react-intl"
import { Logo, LogoMark } from "@/components/Logo"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { useAuth } from "@/hooks/useAuth"
import { captureWhenReady } from "@/lib/analyticsReady"
import { learnYouTubeData } from "@/lib/analyticsYouTubeData"
import { cn } from "@/lib/utils"
import type { SharedChat } from "@/services/chatShareLinks"
import { SharedChatViewer } from "./SharedChatMedia"
import { postAnchor, SharedChatPosts } from "./SharedChatPosts"
import { SharedChatTranscript } from "./SharedChatTranscript"
import { chatVisuals } from "./sharedChatMessages"
import { sharedChatTitle } from "./sharedChatText"
import { StartOwnChatPanel, type StartViewer } from "./StartOwnChat"

type Tab = "chat" | "posts"

const captureStart = (viewer: StartViewer) => { analytics.capture("shared_chat_start_clicked", { viewer }) }

/** The end of what scrolls stays clear of the panel fixed below it, and of the cookie banner under that. */
const CLEAR_OF_PANEL = "pb-[calc(9.5rem+var(--cookie-banner-reserve,0px))] sm:pb-28"

/** Whose chat it is stays unsaid: the logo, its name and that it is read-only. */
function SharedChatHeader({ title }: { title: string }) {
  const intl = useIntl()
  return (
    <header className="flex h-14 items-center gap-3 px-3 sm:px-5">
      <Link href="/" className="tap-target shrink-0 rounded-md outline-none focus-visible:ring-2 focus-visible:ring-ring">
        <Logo className="max-sm:hidden" />
        <LogoMark className="block h-[30px] w-5 sm:hidden" />
        <span className="sr-only sm:hidden">Postory</span>
      </Link>
      <span aria-hidden className="h-5 w-px shrink-0 bg-line2" />
      <h1 className="ph-no-capture min-w-0 flex-1 truncate text-[15px] font-title tracking-[-0.02em] text-ink">{title}</h1>
      <span className="flex shrink-0 items-center gap-1.5 text-xs text-dim sm:text-[13px]">
        <Globe className="size-3.5" aria-hidden />
        <span className="max-sm:hidden">
          {intl.formatMessage({ id: "shared_chat.badge", defaultMessage: "Public chat, read-only" })}
        </span>
        <span className="sm:hidden">
          {intl.formatMessage({ id: "shared_chat.badge_short", defaultMessage: "Read-only" })}
        </span>
      </span>
    </header>
  )
}

/**
 * A chat its owner made public, read by anyone with the link: the conversation, its posts beside
 * it (a second tab on a phone) and, in the composer's place, the way to a chat of one's own. It asks no private
 * API: everything drawn came with the page.
 */
export function SharedChatView({ chat }: { chat: SharedChat }) {
  const intl = useIntl()
  const [tab, setTab] = useState<Tab>("chat")
  const [openMedia, setOpenMedia] = useState<string | null>(null)
  const visuals = useMemo(() => chatVisuals(chat), [chat])
  const hasPosts = chat.posts.length > 0

  // One view a load, once it is known who reads.
  const { isAuthenticated, isLoading } = useAuth()
  const viewed = useRef(false)
  useEffect(() => {
    if (isLoading || viewed.current) return
    viewed.current = true
    captureWhenReady("shared_chat_viewed", {
      viewer: isAuthenticated ? "user" : "guest", messages: chat.messages.length, posts: chat.posts.length,
    })
  }, [isAuthenticated, isLoading, chat])

  // The server read these, not the API client: their YouTube names stay out of product analytics too.
  useLayoutEffect(() => learnYouTubeData(chat), [chat])

  // Both tabs share the page's scroll: the chat is found again where it was left, the posts from their top.
  const chatScroll = useRef(0)
  const [target, setTarget] = useState<{ post: number } | null>(null)
  const show = useCallback((next: Tab, post?: number) => {
    if (next === "posts") chatScroll.current = window.scrollY
    setTab(next)
    setTarget(post === undefined ? null : { post })
  }, [])
  const firstTab = useRef(true)
  useLayoutEffect(() => {
    if (firstTab.current) {
      firstTab.current = false
      return
    }
    // Side by side nothing is hidden, so nothing moves.
    if (window.matchMedia("(min-width: 64rem)").matches) return
    window.scrollTo(0, tab === "chat" ? chatScroll.current : 0)
  }, [tab])
  useLayoutEffect(() => {
    if (!target) return
    const heading = document.getElementById(postAnchor(target.post))
    heading?.scrollIntoView({ block: "start" })
    heading?.focus({ preventScroll: true })
  }, [target])
  const openPost = useCallback((post: number) => show("posts", post), [show])

  const chatLabel = intl.formatMessage({ id: "shared_chat.tab_chat", defaultMessage: "Chat" })
  const postsLabel = intl.formatMessage({ id: "shared_chat.tab_posts", defaultMessage: "Posts" })
  const transcript = (
    <div className={cn("ph-no-capture mx-auto w-full max-w-3xl px-3 pt-6 sm:px-5", CLEAR_OF_PANEL)}>
      <SharedChatTranscript chat={chat} onOpenMedia={setOpenMedia} onOpenPost={openPost} />
    </div>
  )
  const bar = (tabs?: ReactNode) => (
    <div className="sticky top-0 z-20 border-b border-line2 bg-background">
      <SharedChatHeader title={sharedChatTitle(chat, intl)} />
      {tabs}
    </div>
  )

  return (
    <div data-cookie-reserve className="min-h-dvh bg-background">
      {hasPosts ? (
        <Tabs value={tab} onValueChange={(next) => show(next as Tab)} className="block">
          {bar(
            <div className="px-3 pb-2 lg:hidden">
              <TabsList className="w-full sm:w-full group-data-[orientation=horizontal]/tabs:h-11">
                <TabsTrigger value="chat" className="tap-target h-full sm:flex-1">{chatLabel}</TabsTrigger>
                <TabsTrigger value="posts" className="tap-target h-full sm:flex-1">
                  {postsLabel} <span className="tabular-nums text-dim">{chat.posts.length}</span>
                </TabsTrigger>
              </TabsList>
            </div>,
          )}
          <div className="lg:grid lg:grid-cols-[minmax(0,1fr)_28rem] xl:grid-cols-[minmax(0,1fr)_32rem]">
            {/* Both stay drawn: side by side from lg, one at a time below it. */}
            <TabsContent forceMount value="chat" className="m-0 min-w-0 data-[state=inactive]:hidden lg:data-[state=inactive]:block">
              <main>{transcript}</main>
            </TabsContent>
            <TabsContent forceMount value="posts" className="m-0 min-w-0 data-[state=inactive]:hidden lg:data-[state=inactive]:block">
              <aside
                aria-label={postsLabel}
                data-testid="shared-chat-posts"
                className={cn(CLEAR_OF_PANEL, "mx-auto max-w-xl px-3 pt-5 lg:sticky lg:top-[calc(3.5rem+1px)] lg:h-[calc(100dvh-3.5rem-1px)] lg:max-w-none lg:overflow-y-auto lg:border-l lg:border-line2 lg:bg-panel lg:px-5 lg:pb-8")}
              >
                <h2 className="mb-5 text-base font-title text-ink max-lg:sr-only">{postsLabel}</h2>
                <SharedChatPosts posts={chat.posts} />
              </aside>
            </TabsContent>
          </div>
        </Tabs>
      ) : (
        <>
          {bar()}
          <main>{transcript}</main>
        </>
      )}

      {/* Where the chat's composer stands. */}
      <div
        className={cn(
          "pointer-events-none fixed inset-x-0 bottom-0 z-10 bg-gradient-to-t from-background from-60% to-transparent px-3 pb-[calc(max(0.75rem,env(safe-area-inset-bottom))+var(--cookie-banner-reserve,0px))] pt-8 sm:px-5 sm:pb-3",
          hasPosts && "lg:right-[28rem] xl:right-[32rem]",
        )}
      >
        <div className="pointer-events-auto mx-auto max-w-3xl">
          <StartOwnChatPanel onStart={captureStart} />
        </div>
      </div>

      <SharedChatViewer visuals={visuals} url={openMedia} onUrlChange={setOpenMedia} />
    </div>
  )
}
