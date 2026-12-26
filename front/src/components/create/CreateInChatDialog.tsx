"use client"

import { ExternalLink, FileText, Loader2, Plus, X } from "lucide-react"
import { useIntl } from "react-intl"

import { ChatInput } from "@/components/chat/ChatInput"
import type { LibraryPick } from "@/components/chat/attachments/useChatAttachments"
import { ComposerToolConnectorsContext } from "@/components/chat/composer/composerToolConnectors"
import { StartNotices } from "@/components/start/StartNotices"
import { AiImageSettings } from "@/components/media/AiImageSettings"
import { AiVideoSettingsPanel } from "@/components/media/AiVideoDialog"
import { AI_BODY, AI_HEADER, AI_TITLE, AI_WINDOW_MOBILE } from "@/components/media/promptBar"
import { MATCH_ASPECT } from "@/services/aiImages"
import { Button } from "@/components/ui/button"
import {
  ResponsiveModal,
  ResponsiveModalContent,
  ResponsiveModalDescription,
  ResponsiveModalHeader,
  ResponsiveModalTitle,
} from "@/components/ui/responsive-modal"
import type { ConnectorResponse } from "@/types/connector"

import { useCreateInChat, type CreateInChatRequest } from "./useCreateInChat"

const NO_CONNECTORS: ConnectorResponse[] = []
const HOME_TOOL_CONNECTORS = { available: true } as const

interface CreateInChatDialogProps {
  /** What it opens with; null: closed. */
  request: CreateInChatRequest | null
  onOpenChange: (open: boolean) => void
  /** The post editor's: the chat was made and opened in its new tab. */
  onStarted?: (sessionId: string) => void
}

/**
 * Create image / Create video ("…"): the
 * image or video settings on top, and under them Home's own composer — the same `ChatInput`, accounts, skills,
 * @elements, files and Send. Send starts a normal chat (`useCreateInChat`), where the user keeps refining it.
 * Replaces the standalone Generate windows on the Media page and in the post editor.
 */
export function CreateInChatDialog({ request, onOpenChange, onStarted }: CreateInChatDialogProps) {
  return (
    <ResponsiveModal open={!!request} onOpenChange={onOpenChange} variant="dialog">
      {request && <CreateInChatContent request={request} onStarted={(id) => { onStarted?.(id); onOpenChange(false) }} />}
    </ResponsiveModal>
  )
}

function CreateInChatContent({ request, onStarted }: { request: CreateInChatRequest; onStarted: (sessionId: string) => void }) {
  const intl = useIntl()
  const { formatMessage } = intl
  const { chat, submit, sendBlockedReason, videoSettings, usePost, setUsePost, addPostFile, addedPostFiles, blocked } = useCreateInChat(request, { onStarted })
  const { imageSettings, attachments } = chat
  const video = request.kind === "video"
  const starting = chat.isCreating && !blocked
  const hasPhotos = attachments.items.some((item) => !item.video && !item.document && item.status !== "error")
  const videoId = attachments.items.find((item) => (item.video || item.photo?.video) && item.status === "ready")?.photo?.id ?? null
  const shapes = hasPhotos ? [MATCH_ASPECT, ...imageSettings.aspects] : imageSettings.aspects
  const postText = request.post?.text.trim() ?? ""
  const postFiles = (request.post?.media ?? []).filter((pick) => !addedPostFiles.has(pick.id))

  const header = request.post && (postText || postFiles.length > 0) ? (
    <div className="flex min-w-0 flex-col gap-2 px-3 pt-3" data-testid="create-in-chat-post">
      {postText && usePost && (
        <div className="flex min-w-0 items-start gap-2 rounded-xl border border-line2 bg-glass-chip/40 px-3 py-2" data-testid="create-in-chat-post-text">
          <FileText className="mt-0.5 size-3.5 shrink-0 text-dim" aria-hidden />
          <div className="min-w-0 flex-1">
            <p className="text-[12px] font-medium text-dim">{formatMessage({ id: "create_in_chat.post_text", defaultMessage: "Your post" })}</p>
            <p className="line-clamp-2 whitespace-pre-wrap text-sm text-ink [overflow-wrap:anywhere]">{postText}</p>
          </div>
          <Button
            type="button" variant="ghost" size="icon-xs" className="shrink-0"
            aria-label={formatMessage({ id: "create_in_chat.post_text_remove", defaultMessage: "Don't send the post's text" })}
            data-testid="create-in-chat-post-text-remove"
            onClick={() => setUsePost(false)}
          >
            <X className="size-3.5" aria-hidden />
          </Button>
        </div>
      )}
      {postText && !usePost && (
        <button type="button" className="tap-target self-start text-[12px] text-dim hover:text-ink hover:underline" data-testid="create-in-chat-post-text-add" onClick={() => setUsePost(true)}>
          {formatMessage({ id: "create_in_chat.post_text_add", defaultMessage: "+ Add the post's text" })}
        </button>
      )}
      {postFiles.length > 0 && (
        <div className="flex min-w-0 flex-wrap items-center gap-2" data-testid="create-in-chat-post-media">
          <span className="text-[12px] text-dim">{formatMessage({ id: "create_in_chat.post_media", defaultMessage: "Post's media" })}</span>
          {postFiles.map((pick) => <PostFileTile key={pick.id} pick={pick} onAdd={() => addPostFile(pick)} />)}
        </div>
      )}
    </div>
  ) : undefined

  return (
    <ResponsiveModalContent
      data-testid="create-in-chat"
      data-kind={request.kind}
      className="h-[92dvh] max-h-[92dvh] sm:max-w-6xl md:h-[min(900px,94vh)] md:max-h-[94vh]"
      classNameWrapperMobile={AI_WINDOW_MOBILE}
    >
      <ResponsiveModalHeader className={AI_HEADER}>
        <ResponsiveModalTitle className={AI_TITLE}>
          {video
            ? formatMessage({ id: "create_in_chat.title_video", defaultMessage: "Create video" })
            : formatMessage({ id: "create_in_chat.title_image", defaultMessage: "Create image" })}
        </ResponsiveModalTitle>
        <ResponsiveModalDescription data-testid="create-in-chat-subtitle">
          {formatMessage({ id: "create_in_chat.subtitle", defaultMessage: "A new chat — the same as on Home. Keep refining it there." })}
        </ResponsiveModalDescription>
      </ResponsiveModalHeader>

      <div className={AI_BODY} data-vaul-no-drag data-testid="create-in-chat-settings">
        {video && videoSettings.retiredFrom && videoSettings.model && (
          <p className="mb-3 text-sm text-muted-foreground" data-testid="create-in-chat-retired">
            {formatMessage({ id: "chat.video_mode.retired", defaultMessage: "{old} is no longer offered: set to {model}. " },
              { old: videoSettings.retiredFrom, model: videoSettings.model.label })}
          </p>
        )}
        {video ? (
          <AiVideoSettingsPanel value={videoSettings.value} onChange={videoSettings.save} onClear={videoSettings.clear} hasPhotos={hasPhotos}
            tools={{ value: videoSettings.changer?.id ?? videoSettings.upscaler?.id ?? null, onChange: videoSettings.saveTool, videoId }} />
        ) : (
          <AiImageSettings
            models={imageSettings.models?.models ?? null}
            modelId={imageSettings.modelId}
            onModel={imageSettings.setModel}
            shapes={shapes}
            shape={imageSettings.shapeFor(hasPhotos)}
            onShape={imageSettings.setAspect}
            resolution={{
              options: imageSettings.resolutions,
              value: imageSettings.resolution,
              picked: imageSettings.pickedResolution,
              onChange: imageSettings.setResolution,
            }}
            where={null}
          />
        )}
      </div>

      <div className="shrink-0 border-t border-line2 px-4 py-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] md:px-7 md:py-4" data-testid="create-in-chat-composer">
        {blocked ? (
          <div className="flex flex-wrap items-center justify-between gap-3" data-testid="create-in-chat-blocked">
            <p className="text-sm text-dim">{formatMessage({ id: "create_in_chat.blocked", defaultMessage: "Your chat is ready. Your browser blocked the new tab." })}</p>
            <Button variant="accent" asChild>
              <a href={blocked.href} target="_blank" rel="noopener" onClick={() => onStarted(blocked.sessionId)} data-testid="create-in-chat-open">
                {formatMessage({ id: "create_in_chat.open_chat", defaultMessage: "Open chat" })}
                <ExternalLink className="size-3.5" aria-hidden />
              </a>
            </Button>
          </div>
        ) : (
          <>
          {/* From the Send to the chat page the composer gives way to one line, as Home does ("…").
              Hidden, not unmounted: a failed start brings it back as it was. */}
          {starting && (
            <div role="status" className="mx-auto flex h-[132px] w-full max-w-[900px] items-center justify-center gap-2 rounded-[20px] border border-line2 bg-glass-chip/40 text-sm text-dim" data-testid="create-in-chat-starting">
              <Loader2 className="size-4 animate-spin" aria-hidden />
              {formatMessage({ id: "studio.start.starting_chat", defaultMessage: "Starting a new chat…" })}
            </div>
          )}
          <div className="mx-auto w-full max-w-[900px]" hidden={starting}>
            <StartNotices state={{ ready: true, outOfCredits: !!chat.sendBlockedReason }} draft={chat.chatInputState.state.message} className="mb-2" />
            <ComposerToolConnectorsContext.Provider value={HOME_TOOL_CONNECTORS}>
              <ChatInput
                {...chat.chatInputState}
                header={header}
                onSubmit={submit}
                placeholder={video
                  ? formatMessage({ id: "create_in_chat.placeholder_video", defaultMessage: "Describe the video: what happens, the style, the mood…" })
                  : formatMessage({ id: "create_in_chat.placeholder_image", defaultMessage: "Describe the image: what's in it, the style, the mood…" })}
                connectors={chat.connectors ?? NO_CONNECTORS}
                attachments={attachments}
                imageSettings={imageSettings}
                videoSettings={videoSettings}
                sendBlockedReason={sendBlockedReason}
                media={request.kind}
                sendLabel={formatMessage({ id: "create_in_chat.send", defaultMessage: "Continue in chat" })}
              />
            </ComposerToolConnectorsContext.Provider>
            {/* "Continue in chat" says where Send goes; the post's new tab is the one thing it can't say. */}
            {(chat.error || request.from === "post") && (
              <div className="mt-2 flex flex-wrap items-start justify-between gap-2">
                {chat.error ? (
                  <p role="alert" className="min-w-0 flex-1 rounded-[12px] border border-destructive/50 bg-destructive/10 px-3 py-1 text-sm text-block-text" data-testid="create-in-chat-error">
                    {chat.error}
                  </p>
                ) : <span />}
                {request.from === "post" && (
                  <p className="flex items-center gap-1 text-[12.5px] text-dim" data-testid="create-in-chat-where">
                    <ExternalLink className="size-3.5" aria-hidden />
                    {formatMessage({ id: "create_in_chat.where_post", defaultMessage: "Opens in a new tab — your post stays open" })}
                  </p>
                )}
              </div>
            )}
          </div>
          </>
        )}
      </div>
    </ResponsiveModalContent>
  )
}

/** One of the post's files: a click puts it in the message. */
function PostFileTile({ pick, onAdd }: { pick: LibraryPick; onAdd: () => void }) {
  const { formatMessage } = useIntl()
  const isVideo = pick.media_type === "video"
  return (
    <button
      type="button"
      onClick={onAdd}
      className="group relative size-12 shrink-0 overflow-hidden rounded-lg border border-line2 bg-glass-chip/40"
      aria-label={formatMessage({ id: "create_in_chat.post_media_add", defaultMessage: "Add {name} to the message" }, { name: pick.file_name })}
      data-testid="create-in-chat-post-file"
    >
      {isVideo
        ? <video src={pick.url} muted playsInline preload="metadata" className="size-full object-cover" />
        // eslint-disable-next-line @next/next/no-img-element -- a library file's own URL, any size
        : <img src={pick.url} alt="" className="size-full object-cover" />}
      <span className="absolute inset-0 flex items-center justify-center bg-black/40 opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100">
        <Plus className="size-4 text-white" aria-hidden />
      </span>
    </button>
  )
}
