"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import { useRouter } from "next/navigation"
import analytics from "@/lib/analytics"
import { useIntl } from "react-intl"

import type { LibraryPick } from "@/components/chat/attachments/useChatAttachments"
import { useComposerVideoSettings } from "@/components/chat/videoMode/useComposerVideoSettings"
import type { AiVideoComposerValue } from "@/components/media/useAiVideoForm"
import { SESSION_BASE } from "@/components/studio/agentRoutes"
import { useStudioRail } from "@/components/studio/StudioRailContext"
import type { ChatInputOptions } from "@/components/chat/ChatInput"
import { useStartChat, type StartedChat } from "@/components/start/useStartChat"
import { handOffPendingTurn } from "@/hooks/chat/pendingTurn"
import { videoDefaults } from "@/lib/aiVideoMemory"
import { useAuth } from "@/hooks/useAuth"
import type { SharedSource } from "@/types/session"

/** What a Create image / Create video window starts with. */
export interface CreateInChatRequest {
  kind: "image" | "video"
  /** `media`: the Media page (the chat opens in this tab); `post`: the post editor (a new tab, the post stays). */
  from: "media" | "post"
  /** What opened it, for analytics: `create`, `edit`, `make_video`, `like_this`, `change_video`. */
  action: string
  /** Library files attached at once. */
  picks?: LibraryPick[]
  /** The first pick is the image to change (an Edit). */
  editPick?: boolean
  /** Words put in the box, never sent until Send. */
  text?: string
  /** Video settings put in the composer's pill (a made video's Edit: its own). */
  video?: AiVideoComposerValue | null
  /** A video's Change: the pill takes a changer that takes a clip this long. */
  videoChange?: { seconds: number | null }
  /** The post editor's post: its text (offered as the chat's source) and its files (one click each). */
  post?: { text: string; media: LibraryPick[] }
}

/** A blocked new tab: the chat is made and waits there, opened by a click on its link. */
export interface CreateInChatBlocked {
  sessionId: string
  href: string
}

/** The source the post's text goes as: the user's own post, read by the first turn (`browser_capture.POST_LABEL`). */
export function postSource(text: string): SharedSource {
  return { kind: "post", url: "", title: "Your post", text: text.slice(0, 10_000) }
}

/**
 * The Create image / Create video window's composer: Home's own (`useStartChat`), its photos, words and video
 * settings seeded from `request`, never Home's stashes or unsent draft. Send starts a normal chat: from the Media
 * page it opens here; from the post editor in a new tab opened in the click (no blocked popup), the first turn
 * handed over (`handOffPendingTurn`), the post window left as it was.
 */
export function useCreateInChat(request: CreateInChatRequest, { onStarted }: { onStarted?: (sessionId: string) => void }) {
  const router = useRouter()
  const { formatMessage } = useIntl()
  const { refreshUser } = useAuth()
  const { refreshProjects } = useStudioRail()
  const [usePost, setUsePost] = useState(!!request.post?.text.trim())
  const [blocked, setBlocked] = useState<CreateInChatBlocked | null>(null)
  const usePostRef = useRef(usePost)
  useEffect(() => { usePostRef.current = usePost })
  // A window with no words of its own says what it makes (12-13: a scene alone was asked "image, video or post?").
  const opening = request.kind === "video"
    ? formatMessage({ id: "create_in_chat.text_video", defaultMessage: "Make a video: " })
    : formatMessage({ id: "create_in_chat.text_image", defaultMessage: "Make an image: " })

  const started = ({ id }: StartedChat, tab: Window | null | undefined) => {
    analytics.capture("create_in_chat_sent", { kind: request.kind, from: request.from, action: request.action, with_post: usePostRef.current })
    refreshUser().catch(() => {})
    refreshProjects()
    const href = `${SESSION_BASE}/${id}`
    if (request.from === "media") {
      router.push(href)
      return
    }
    handOffPendingTurn(id)
    if (tab && !tab.closed) {
      tab.location.href = href
      onStarted?.(id)
    } else {
      setBlocked({ sessionId: id, href })
      chat.release()
    }
  }

  const chat = useStartChat<Window | null>({
    imageSource: "composer_start",
    sharedSource: () => (usePostRef.current && request.post?.text.trim() ? postSource(request.post.text) : undefined),
    analytics: () => ({ entry_from: `create_${request.kind}_${request.from}` }),
    // A tab opened in the Send click itself is no popup to block; it waits blank until the chat is made.
    prepare: request.from === "post" ? () => window.open("about:blank", "_blank") : undefined,
    onStarted: started,
    onFailed: (tab) => { if (tab && !tab.closed) tab.close() },
  })

  // The video settings are held here: the panel above and the composer's pill are one state.
  const videoSettings = useComposerVideoSettings(chat.isVerified)
  const { save: saveVideo, hold: holdVideo, pickChanger, catalogue: videoCatalogue } = videoSettings

  // The request's words, files and video settings go in once, as the window opens.
  const { setMessage } = chat.chatInputState.actions
  const { addFromLibrary } = chat.attachments
  const seeded = useRef(false)
  useEffect(() => {
    if (seeded.current) return
    seeded.current = true
    setMessage(request.text ?? opening)
    const picks = request.picks ?? []
    if (picks.length) {
      if (request.editPick) {
        addFromLibrary(picks.slice(0, 1), { edit: true })
        if (picks.length > 1) addFromLibrary(picks.slice(1))
      } else {
        addFromLibrary(picks)
      }
    }
    if (request.video) saveVideo(request.video)
    // Create image: a video model remembered from Home would make it a video ask (its placeholder, its
    // pill, its video_defaults); this window holds none, and Home's remembered pick is left as it was.
    else if (request.kind === "image") holdVideo(null)
    analytics.capture("create_in_chat_opened", { kind: request.kind, from: request.from, action: request.action, picks: picks.length })
  }, [request, setMessage, addFromLibrary, saveVideo, holdVideo, opening])

  // A Change's changer, once the models are known (the pick reads their lengths).
  const changerSeeded = useRef(false)
  useEffect(() => {
    if (!request.videoChange || !videoCatalogue || changerSeeded.current) return
    changerSeeded.current = true
    pickChanger(request.videoChange.seconds)
  }, [request.videoChange, videoCatalogue, pickChanger])

  /** One of the post's files into the message (its tile leaves the row). */
  const [addedPostFiles, setAddedPostFiles] = useState<ReadonlySet<string>>(() => new Set())
  const addPostFile = useCallback((pick: LibraryPick) => {
    addFromLibrary([pick])
    setAddedPostFiles((prev) => new Set(prev).add(pick.id))
  }, [addFromLibrary])

  // The message says which window it came from, whatever is typed over the box's first words: the agent makes that, and
  // an image's starts on the picked image's price, not a chat message's.
  const submit = (options: ChatInputOptions) =>
    chat.submit(request.kind === "image"
      ? { ...options, imageDefaults: { ...options.imageDefaults, asked: true } }
      : { ...options, videoDefaults: { ...(options.videoDefaults ?? videoDefaults()), asked: true } })

  // The window's own opening words with nothing added ask for nothing: sent, they bought a paid "what should be in it?".
  // Send waits for a description, a file or the post's text.
  const nothingAsked = chat.chatInputState.state.message.trim() === opening.trim()
    && chat.attachments.items.length === 0 && chat.attachments.posts.items.length === 0 && !(usePost && request.post?.text.trim())
  const sendBlockedReason = chat.sendBlockedReason ?? (!nothingAsked ? null : request.kind === "video"
    ? formatMessage({ id: "create_in_chat.describe_video", defaultMessage: "Describe the video first" })
    : formatMessage({ id: "create_in_chat.describe_image", defaultMessage: "Describe the image first" }))

  return { chat, submit, sendBlockedReason, videoSettings, usePost, setUsePost, addPostFile, addedPostFiles, blocked }
}
