"use client"

import * as React from "react"
import { useRouter } from "next/navigation"
import { useIntl } from "react-intl"
import { ArrowUp, Loader2 } from "lucide-react"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import {
  ResponsiveModal,
  ResponsiveModalContent,
  ResponsiveModalHeader,
  ResponsiveModalTitle,
} from "@/components/ui/responsive-modal"
import {
  ModelDropdown,
  PostTypeDropdown,
  LengthDropdown,
  LanguageDropdown,
  AccountDropdown,
} from "@/components/chat/dropdowns"
import { useChatInputState } from "@/hooks/useChatInputState"
import { useIsMobile } from "@/hooks/useIsMobile"
import { getDropdownVisibility } from "@/config/modeDropdowns"
import { createSession } from "@/services/sessions"
import { safeSessionStorage } from "@/lib/safeStorage"
import { useAuth } from "@/hooks/useAuth"
import type { ConnectorResponse } from "@/types/connector"
import type { DropdownOption } from "@/types/reference"

interface CustomizeDrawerProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  postId: string
  postContent: string
  /** When the source post is a thread, all ordered parts (part 1 == postContent). */
  postParts?: string[]
  isThread?: boolean
  socialConnectionId?: string | null
  connectors?: ConnectorResponse[]
  /** The ask it opens with, ready to send (a list card's Recreate). */
  initialMessage?: string
}

export function CustomizeDrawer({
  open,
  onOpenChange,
  postId,
  postContent,
  postParts,
  isThread = false,
  socialConnectionId,
  connectors = [],
  initialMessage = "",
}: CustomizeDrawerProps) {
  const router = useRouter()
  const isMobile = useIsMobile()
  const { refreshUser } = useAuth()
  const { formatMessage } = useIntl()
  const [message, setMessage] = React.useState("")
  const [isSubmitting, setIsSubmitting] = React.useState(false)
  const textareaRef = React.useRef<HTMLTextAreaElement>(null)

  const {
    state,
    actions,
    referenceData,
    isLoadingRefs,
  } = useChatInputState()

  // Reset state when drawer opens (wait for referenceData)
  const hasResetRef = React.useRef(false)
  React.useEffect(() => {
    if (open && referenceData) {
      if (!hasResetRef.current) {
        setMessage(initialMessage)
        setIsSubmitting(false)
        actions.resetToDefaults()
        // Pre-select the post's account if it has one
        if (socialConnectionId) {
          actions.setSelectedConnectionId(socialConnectionId)
        }
        // Thread sources lock the post format to "thread" so the customized
        // output stays a thread.
        if (isThread) {
          const threadType = referenceData.postTypes.find((t) => t.slug === "thread")
          if (threadType) {
            actions.setSelectedPostType({ slug: threadType.slug, name: threadType.name })
          }
        }
        hasResetRef.current = true
      }
    }
    if (!open) {
      hasResetRef.current = false
    }
  }, [open, referenceData]) // eslint-disable-line react-hooks/exhaustive-deps

  // Auto-resize textarea
  const adjustTextareaHeight = React.useCallback(() => {
    const textarea = textareaRef.current
    if (textarea) {
      textarea.style.height = "auto"
      textarea.style.height = `${Math.min(textarea.scrollHeight, 200)}px`
      textarea.style.overflowY = textarea.scrollHeight > 200 ? "auto" : "hidden"
    }
  }, [])

  React.useEffect(() => {
    adjustTextareaHeight()
    const id = requestAnimationFrame(adjustTextareaHeight)
    return () => cancelAnimationFrame(id)
  }, [message, adjustTextareaHeight])

  const handleSubmit = async () => {
    if (isSubmitting || !state.selectedMode) return
    setIsSubmitting(true)

    // Compose message: post content at top, user instruction below (if any).
    // For threads, include every part so the AI customizes the whole thread.
    const sourceContent =
      isThread && postParts && postParts.length > 0
        ? postParts.map((p, i) => `[${i + 1}/${postParts.length}] ${p}`).join("\n\n")
        : postContent
    const instruction = message.trim()
    const fullMessage = instruction
      ? `${sourceContent}\n\n${instruction}`
      : sourceContent

    try {
      const { id } = await createSession({
        message: fullMessage,
        mode: state.selectedMode,
        postType: state.selectedPostType ?? undefined,
        model: state.selectedModel ?? undefined,
        charLimit: state.selectedLength ? parseInt(state.selectedLength, 10) : undefined,
        languages: state.selectedLanguages.length > 0 ? state.selectedLanguages : undefined,
        socialConnectionId: state.selectedConnectionId ?? undefined,
        sourcePostId: postId,
        studioSource: "draft",
      })
      safeSessionStorage.setItem(`pending_message_${id}`, fullMessage)
      refreshUser().catch(() => {})
      onOpenChange(false)
      router.push(`/studio/${id}`)
    } catch (err) {
      console.error("Failed to create session:", err)
      toast(formatMessage({ id: "chat.input.error_toast", defaultMessage: "Something went wrong, please try again." }))
      setIsSubmitting(false)
    }
  }

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !isMobile) {
      e.preventDefault()
      handleSubmit()
    }
  }

  // Dropdown visibility based on selected mode
  const { allIds } = React.useMemo(
    () => getDropdownVisibility(state.selectedMode?.slug ?? "auto"),
    [state.selectedMode?.slug]
  )

  const showPostType = allIds.includes("post-type")
  const showLength = allIds.includes("length")
  const showLanguage = allIds.includes("language")
  const hasContentSettings = showPostType
  const hasOutputSettings = showLength || showLanguage

  if (isLoadingRefs || !referenceData) return null

  return (
    <ResponsiveModal open={open} onOpenChange={onOpenChange}>
      <ResponsiveModalContent>
        <ResponsiveModalHeader>
          <ResponsiveModalTitle>{formatMessage({ id: "post_card.customize.title", defaultMessage: "Customize with AI" })}</ResponsiveModalTitle>
        </ResponsiveModalHeader>

        <div className="mt-4 flex flex-col gap-6">
          {/* Account selector */}
          {connectors.length > 0 && (
            <div className="space-y-3">
              <h3 className="text-sm font-medium text-muted-foreground">{formatMessage({ id: "chat.toolbar.account", defaultMessage: "Channel" })}</h3>
              <div className="[&_button]:w-full">
                <AccountDropdown
                  connectors={connectors}
                  selectedConnectionId={state.selectedConnectionId ?? null}
                  onSelect={actions.setSelectedConnectionId}
                />
              </div>
            </div>
          )}

          {/* Content Settings */}
          {hasContentSettings && (
            <div className="space-y-3">
              <h3 className="text-sm font-medium text-muted-foreground">{formatMessage({ id: "chat.toolbar.content_settings", defaultMessage: "Content Settings" })}</h3>
              <div className="grid grid-cols-2 gap-2 [&_button]:w-full">
                {showPostType && (
                  <PostTypeDropdown
                    postTypes={referenceData.postTypes}
                    selectedPostType={state.selectedPostType}
                    onSelectPostType={actions.setSelectedPostType}
                    onClear={() => actions.setSelectedPostType(null)}
                    disabled={isThread}
                    disabledReason={isThread ? formatMessage({ id: "post_card.customize.thread_locked", defaultMessage: "Thread posts stay threads. Start a new chat to use a different post format." }) : undefined}
                  />
                )}
              </div>
            </div>
          )}

          {/* Output Settings */}
          {hasOutputSettings && (
            <div className="space-y-3">
              <h3 className="text-sm font-medium text-muted-foreground">{formatMessage({ id: "chat.toolbar.output_settings", defaultMessage: "Output Settings" })}</h3>
              <div className="grid grid-cols-2 gap-2 [&_button]:w-full">
                {showLength && (
                  <LengthDropdown
                    selectedLength={state.selectedLength}
                    onSelect={actions.setSelectedLength}
                    onClear={() => actions.setSelectedLength(null)}
                  />
                )}
                {showLanguage && (
                  <LanguageDropdown
                    languages={referenceData.translations}
                    selectedLanguages={state.selectedLanguages}
                    onToggleLanguage={(lang: DropdownOption, checked: boolean) => {
                      actions.setSelectedLanguages((prev) =>
                        checked ? [...prev, lang] : prev.filter((l) => l.slug !== lang.slug)
                      )
                    }}
                    onClear={() => actions.setSelectedLanguages([])}
                  />
                )}
              </div>
            </div>
          )}

          {/* Textarea + model + send */}
          <div className="rounded-xl border border-border bg-card overflow-hidden">
            <div className="relative px-4 pt-3 pb-1">
              {message.length > 0 && (
                <span className="absolute top-1 right-3 text-xs text-muted-foreground">
                  {message.length}
                </span>
              )}
              <textarea
                ref={textareaRef}
                value={message}
                onChange={(e) => setMessage(e.target.value)}
                onKeyDown={handleKeyDown}
                placeholder={formatMessage({ id: "post_card.customize.placeholder", defaultMessage: "How should I customize this post?" })}
                rows={2}
                className="w-full resize-none bg-transparent text-foreground placeholder:text-muted-foreground outline-none text-base"
              />
            </div>
            <div className="flex items-center justify-end px-3 pb-3">
              <div className="flex items-center gap-2">
                <ModelDropdown
                  models={referenceData.aiModels}
                  selectedModel={state.selectedModel}
                  onSelectModel={(m) => actions.setSelectedModel(m)}
                  variant="ghost"
                />
                <Button
                  variant="accent"
                  size="icon-sm"
                  onClick={handleSubmit}
                  disabled={isSubmitting}
                  aria-label={formatMessage({ id: "composer.assistant.send", defaultMessage: "Send" })}
                >
                  {isSubmitting ? (
                    <Loader2 className="size-4 animate-spin" />
                  ) : (
                    <ArrowUp className="size-4" strokeWidth={2} />
                  )}
                </Button>
              </div>
            </div>
          </div>
        </div>
      </ResponsiveModalContent>
    </ResponsiveModal>
  )
}
