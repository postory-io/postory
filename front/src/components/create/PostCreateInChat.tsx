"use client"

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react"
import { Check, Clapperboard, ExternalLink, Loader2, Plus } from "lucide-react"
import analytics from "@/lib/analytics"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import type { LibraryPick } from "@/components/chat/attachments/useChatAttachments"
import { SESSION_BASE } from "@/components/studio/agentRoutes"
import { Button } from "@/components/ui/button"
import { GradientAiIcon } from "@/components/ui/gradient-ai-icon"
import { RiImageAiLine } from "@/components/ui/reactIconsSubset"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { apiErrorText } from "@/lib/apiErrorText"
import { cn } from "@/lib/utils"
import { listMediaLibrary, type MediaAsset } from "@/services/mediaLibrary"
import type { PostMedia } from "@/types/post"

import { CreateInChatDialog } from "./CreateInChatDialog"
import type { CreateInChatRequest } from "./useCreateInChat"

/** Where a chat's file goes when the user adds it: the post (or the part) the window was opened from. */
export type AttachChatResult = (asset: MediaAsset) => Promise<void>

interface OpenFromPost {
  kind: "image" | "video"
  /** The post's (or the part's) text now. */
  text: string
  /** The post's (or the part's) files now. */
  media: PostMedia[]
  attach: AttachChatResult
}

interface Run {
  sessionId: string
  kind: "image" | "video"
  attach: AttachChatResult
  at: number
}

interface PostCreateInChatValue {
  open: (from: OpenFromPost) => void
  runs: Run[]
}

const PostCreateInChatContext = createContext<PostCreateInChatValue | null>(null)

/** The post editor's Create image / Create video, or null where there is none (a chat's post card). */
export function usePostCreateInChat(): PostCreateInChatValue | null {
  return useContext(PostCreateInChatContext)
}

/** A post's file as a library pick: only files the library holds. */
function postPicks(media: PostMedia[]): LibraryPick[] {
  return media.flatMap((item) => (item.assetId && item.status !== "removed" && item.mediaType !== "audio"
    ? [{ id: item.assetId, file_name: item.fileName, url: item.publicUrl, media_type: item.mediaType, duration_seconds: item.durationSeconds ?? null }]
    : []))
}

/**
 * The post editor's Create image / Create video: its window (`CreateInChatDialog`, the chat in a new tab, the
 * post left open) and the chats it started, whose files `PostChatResults` offers back to the post.
 */
export function PostCreateInChatProvider({ children }: { children: ReactNode }) {
  const [request, setRequest] = useState<CreateInChatRequest | null>(null)
  const pending = useRef<OpenFromPost | null>(null)
  const [runs, setRuns] = useState<Run[]>([])

  const open = useCallback((from: OpenFromPost) => {
    pending.current = from
    setRequest({ kind: from.kind, from: "post", action: "create", post: { text: from.text, media: postPicks(from.media) } })
  }, [])
  const onStarted = useCallback((sessionId: string) => {
    const from = pending.current
    if (!from) return
    setRuns((prev) => [...prev.filter((run) => run.sessionId !== sessionId), { sessionId, kind: from.kind, attach: from.attach, at: Date.now() }])
  }, [])
  const value = useMemo(() => ({ open, runs }), [open, runs])

  return (
    <PostCreateInChatContext.Provider value={value}>
      {children}
      <CreateInChatDialog request={request} onOpenChange={(next) => { if (!next) setRequest(null) }} onStarted={onStarted} />
    </PostCreateInChatContext.Provider>
  )
}

/** The post bar's "AI image" / "AI video": the Create window, the post's (or part's) text and files offered to it. */
export function CreateInChatButton({ kind, label, labelClassName, disabled, tooltip, text, media, attach, variant = "ghost" }: {
  kind: "image" | "video"
  label: string
  labelClassName?: string
  disabled?: boolean
  tooltip?: string
  text: () => string
  media: () => PostMedia[]
  attach: AttachChatResult
  variant?: "outline" | "ghost"
}) {
  const create = usePostCreateInChat()
  if (!create) return null
  const Icon = kind === "video" ? Clapperboard : RiImageAiLine
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span className="inline-flex">
          <Button
            type="button"
            variant={variant}
            size="sm"
            disabled={disabled}
            data-testid={kind === "video" ? "composer-create-video" : "composer-create-image"}
            onClick={(event) => {
              event.stopPropagation()
              create.open({ kind, text: text(), media: media(), attach })
            }}
            className={variant === "ghost"
              ? "h-8 gap-1.5 px-2 text-xs text-muted-foreground hover:text-foreground has-[>svg]:px-2"
              : "h-8 gap-1.5 px-2.5 text-xs"}
          >
            <Icon className="size-4" aria-hidden />
            <span className={labelClassName}>{label}</span>
          </Button>
        </span>
      </TooltipTrigger>
      <TooltipContent>{tooltip || label}</TooltipContent>
    </Tooltip>
  )
}

/** How often a started chat's files are looked for, and for how long. */
const POLL_MS = 6_000
const WATCH_MS = 30 * 60 * 1000

/**
 * The chats this post's Create image / Create video started (the result back in the post): each
 * one's state and link, and every file it made with "Add to post". Read from the library (`session_id`) while the
 * editor is open; a file it makes later is first in the library's "From library" anyway.
 */
export function PostChatResults({ className }: { className?: string }) {
  const create = usePostCreateInChat()
  const runs = create?.runs ?? []
  if (runs.length === 0) return null
  return (
    <div className={cn("flex flex-col gap-2", className)} data-testid="post-chat-results">
      {runs.map((run) => <RunRow key={run.sessionId} run={run} />)}
    </div>
  )
}

function RunRow({ run }: { run: Run }) {
  const intl = useIntl()
  const { formatMessage } = intl
  const [files, setFiles] = useState<MediaAsset[]>([])
  const [added, setAdded] = useState<ReadonlySet<string>>(() => new Set())
  const [adding, setAdding] = useState<string | null>(null)

  useEffect(() => {
    let stopped = false
    const read = () => {
      if (stopped || Date.now() - run.at > WATCH_MS) return
      listMediaLibrary({ sessionId: run.sessionId, limit: 12 })
        .then((page) => { if (!stopped) setFiles(page.items) })
        .catch(() => {})
    }
    read()
    const timer = window.setInterval(read, POLL_MS)
    window.addEventListener("focus", read)
    return () => {
      stopped = true
      window.clearInterval(timer)
      window.removeEventListener("focus", read)
    }
  }, [run.sessionId, run.at])

  const add = async (asset: MediaAsset) => {
    setAdding(asset.id)
    try {
      await run.attach(asset)
      setAdded((prev) => new Set(prev).add(asset.id))
      analytics.capture("create_in_chat_added_to_post", { kind: run.kind, media_type: asset.media_type })
    } catch (err) {
      toast.error(formatMessage({ id: "create_in_chat.add_failed", defaultMessage: "Couldn't add it to the post." }), {
        description: apiErrorText(err, intl) || undefined,
      })
    } finally {
      setAdding(null)
    }
  }

  return (
    <div className="flex min-w-0 flex-wrap items-center gap-2 rounded-xl border border-line2 bg-glass-chip/40 px-3 py-2" data-testid="post-chat-run">
      <GradientAiIcon className="size-4 shrink-0" />
      <span className="text-sm text-ink">
        {files.length === 0
          ? formatMessage({ id: "create_in_chat.run_working", defaultMessage: "Creating in chat…" })
          : formatMessage({ id: "create_in_chat.run_ready", defaultMessage: "Made in chat" })}
      </span>
      {files.length === 0 && <Loader2 className="size-3.5 animate-spin text-dim" aria-hidden />}
      <a href={`${SESSION_BASE}/${run.sessionId}`} target="_blank" rel="noopener" className="tap-target inline-flex items-center gap-1 text-[12px] text-dim hover:text-ink hover:underline" data-testid="post-chat-run-open">
        {formatMessage({ id: "create_in_chat.open_chat", defaultMessage: "Open chat" })}
        <ExternalLink className="size-3" aria-hidden />
      </a>
      {files.length > 0 && (
        <div className="flex basis-full flex-wrap gap-2">
          {files.map((asset) => {
            const done = added.has(asset.id)
            return (
              <div key={asset.id} className="flex items-center gap-2 rounded-lg border border-line2 p-1 pr-2" data-testid="post-chat-file">
                {asset.media_type === "video"
                  ? <video src={asset.url} muted playsInline preload="metadata" className="size-12 rounded-md object-cover" />
                  // eslint-disable-next-line @next/next/no-img-element -- a library file's own URL, any size
                  : <img src={asset.url} alt="" className="size-12 rounded-md object-cover" />}
                <Button
                  type="button" size="sm" variant={done ? "ghost" : "outline"}
                  disabled={done || adding !== null}
                  onClick={() => void add(asset)}
                  data-testid="post-chat-file-add"
                >
                  {done ? <Check className="size-3.5" aria-hidden /> : adding === asset.id ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : <Plus className="size-3.5" aria-hidden />}
                  {done
                    ? formatMessage({ id: "create_in_chat.added", defaultMessage: "Added" })
                    : formatMessage({ id: "create_in_chat.add_to_post", defaultMessage: "Add to post" })}
                </Button>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
