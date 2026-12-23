"use client"

import { useCallback, useEffect, useRef, useState, type SyntheticEvent } from "react"
import { ImageOff, Loader2, RotateCw } from "lucide-react"
import { useIntl } from "react-intl"

import { AI_FOOTER, AI_HEADER, AI_TITLE, AI_WINDOW_MOBILE } from "@/components/media/promptBar"
import { Button } from "@/components/ui/button"
import { EmptyState } from "@/components/ui/empty-state"
import {
  ResponsiveModal, ResponsiveModalContent, ResponsiveModalDescription, ResponsiveModalHeader, ResponsiveModalTitle,
} from "@/components/ui/responsive-modal"
import { useAuth } from "@/hooks/useAuth"
import analytics from "@/lib/analytics"
import type { BackdropSettings } from "@/lib/backdropGeometry"
import { reportClientError } from "@/lib/reportClientError"
import { cn } from "@/lib/utils"
import { ApiError, isLimitError } from "@/services/api"
import { putOnBackground, readBackdrop, removeBackground, type BackdropResult, type BackdropState } from "@/services/backdrops"

import {
  backdropErrorText, isBackgroundRefusal, rememberBackdrop, rememberedStart, startFromRecipe, type BackdropChoice,
} from "./backdropChoice"
import { BackdropPicker } from "./BackdropPicker"
import { BackdropPreview } from "./BackdropPreview"
import { BackdropSettingsPanel } from "./BackdropSettingsPanel"

/** The picture the window works on: a Media file, a post's image or a chat photo, by its own id. */
export interface BackdropTarget {
  imageId: string
  /** Shown at once, while the window reads what the picture was made from. */
  url: string
  width?: number | null
  height?: number | null
}

/** Where the window was opened from (its analytics `source`). */
export type BackdropSource = "media" | "chat" | "chat_post" | "message_box" | "composer"

export interface BackdropDialogProps {
  /** Null: closed. */
  target: BackdropTarget | null
  source: BackdropSource
  onClose: () => void
  /** The new file, or the original after "Remove background". The window closes once it settles; a throw keeps it open. */
  onDone: (result: BackdropResult) => void | Promise<void>
}

type Work = "apply" | "remove" | null

const own = (event: SyntheticEvent) => event.stopPropagation()

/** "Put on a background": the picture on a background of the user's own, as it will be saved, and what it is made with. */
export function BackdropDialog({ target, source, onClose, onDone }: BackdropDialogProps) {
  const [working, setWorking] = useState<Work>(null)
  // The last picture stays while the window fades out.
  const [shown, setShown] = useState(target)
  if (target && target !== shown) setShown(target)

  return (
    // Drawn through a portal, yet React hands its events to the host's parents too: a key, a click, a paste or a file
    // dropped here is never the viewer's, the card's or the composer's.
    <div className="contents" onKeyDown={own} onPaste={own} onClick={own} onPointerDown={own}
      onDragEnter={own} onDragOver={own} onDragLeave={own} onDrop={own}>
      <ResponsiveModal open={!!target} onOpenChange={(next) => { if (!next && !working) onClose() }} variant="dialog" autoFocus>
        <ResponsiveModalContent
          data-testid="backdrop-dialog"
          className={cn(
            "h-[94dvh] max-h-[94dvh] sm:max-w-6xl md:h-[min(832px,94vh)] md:max-h-[94vh]",
            // It cannot close while it saves: its × says so.
            working && "[&>[data-slot=dialog-close]]:pointer-events-none [&>[data-slot=dialog-close]]:opacity-50",
          )}
          classNameWrapperMobile={AI_WINDOW_MOBILE}
          // Escape in a search with words clears it, never closes the window.
          onEscapeKeyDown={(event) => {
            const field = event.target
            if (field instanceof HTMLInputElement && field.type === "search" && field.value) event.preventDefault()
          }}
        >
          {shown && (
            <BackdropBody key={shown.imageId} target={shown} source={source} onClose={onClose} onDone={onDone}
              working={working} onWorking={setWorking} />
          )}
        </ResponsiveModalContent>
      </ResponsiveModal>
    </div>
  )
}

interface BodyProps extends Omit<BackdropDialogProps, "target"> {
  target: BackdropTarget
  working: Work
  onWorking: (work: Work) => void
}

/** Mounted with the window, so each opening reads the picture anew. */
function BackdropBody({ target, source, onClose, onDone, working, onWorking }: BodyProps) {
  const intl = useIntl()
  const { formatMessage } = intl
  const userId = useAuth().user?.id ?? null
  const { imageId } = target
  const tabs = useRef<HTMLDivElement>(null)
  const [state, setState] = useState<BackdropState | null>(null)
  const [readError, setReadError] = useState<unknown>(null)
  const [attempt, setAttempt] = useState(0)
  const [last] = useState(() => rememberedStart(userId))
  // What the user changed here, over what the window opened with; undefined: nothing chosen yet.
  const [picked, setPicked] = useState<BackdropChoice | null | undefined>(undefined)
  const [changes, setChanges] = useState<Partial<BackdropSettings>>({})
  const [sizes, setSizes] = useState<Record<string, [number, number]>>({})
  const [error, setError] = useState<string | null>(null)

  const focusTabs = useCallback(() => {
    requestAnimationFrame(() => tabs.current?.querySelector<HTMLElement>('[role="radio"][aria-checked="true"]')?.focus())
  }, [])

  useEffect(() => {
    let current = true
    readBackdrop(imageId).then(
      (next) => {
        if (!current) return
        setState(next)
        analytics.capture("backdrop_opened", { source, framed: !!next.backdrop })
        // "Try again" had the focus and is gone.
        if (attempt) focusTabs()
      },
      (err: unknown) => {
        if (!current) return
        setReadError(err)
        if (!(err instanceof ApiError)) reportClientError("read an image's background", err)
      },
    )
    return () => { current = false }
  }, [imageId, source, attempt, focusTabs])

  const framed = !!state?.backdrop
  const start = state?.backdrop ? startFromRecipe(state.backdrop) : last
  const settings: BackdropSettings = { ...start.settings, ...changes }
  const chosen = picked === undefined ? (state ? start.choice : null) : picked
  const size = chosen ? sizes[chosen.ref] ?? (chosen.width && chosen.height ? [chosen.width, chosen.height] as [number, number] : null) : null
  const originalGone = !!state && !state.original
  // Reading a deleted image again changes nothing.
  const imageGone = readError instanceof ApiError && readError.code === "image_not_found"

  const choose = useCallback((choice: BackdropChoice) => {
    setPicked(choice)
    setError(null)
  }, [])
  const change = (next: Partial<BackdropSettings>) => {
    setChanges((prev) => ({ ...prev, ...next }))
    setError(null)
  }
  const keepSize = useCallback((ref: string, next: [number, number]) => setSizes((prev) => ({ ...prev, [ref]: next })), [])
  /** The preview could not show it: another must be picked. One remembered from last time goes quietly. */
  const unreadable = () => {
    setPicked(null)
    if (framed || picked) setError(formatMessage({ id: "backdrop.error.background_unreadable", defaultMessage: "That background can’t be read. Choose another one." }))
  }
  /** The server refused the chosen background: nothing is chosen, here and next time. */
  const dropChosen = () => {
    setPicked(null)
    if (last.choice && last.choice.ref === chosen?.ref) rememberBackdrop(userId, null, last.settings)
  }

  const run = async (work: "apply" | "remove") => {
    if (working || (work === "apply" && !chosen)) return
    onWorking(work)
    setError(null)
    try {
      const result = work === "apply" && chosen ? await putOnBackground(imageId, chosen.ref, settings) : await removeBackground(imageId)
      if (work === "apply" && chosen) {
        rememberBackdrop(userId, chosen, settings)
        analytics.capture("backdrop_applied", { source, background: chosen.kind, ...settings })
      } else {
        analytics.capture("backdrop_removed", { source })
      }
      await onDone(result)
      onWorking(null)
      onClose()
    } catch (err) {
      onWorking(null)
      analytics.capture("backdrop_failed", { source, code: err instanceof ApiError ? err.code ?? String(err.status) : "unknown" })
      if (!(err instanceof ApiError)) reportClientError("put on a background", err)
      // A limit has its own dialog.
      if (!isLimitError(err)) setError(backdropErrorText(err, intl))
      if (isBackgroundRefusal(err)) {
        dropChosen()
        focusTabs()
      }
    }
  }

  const blocked = !!readError || originalGone
  const blockedTitle = originalGone
    ? formatMessage({ id: "backdrop.original_gone", defaultMessage: "The original image was deleted" })
    : formatMessage({ id: "backdrop.read_failed", defaultMessage: "Couldn’t open this image" })
  return (
    <>
      <ResponsiveModalHeader className={AI_HEADER}>
        <ResponsiveModalTitle className={AI_TITLE}>
          {formatMessage({ id: "backdrop.title", defaultMessage: "Put on a background" })}
        </ResponsiveModalTitle>
        <ResponsiveModalDescription className={blocked ? "sr-only" : undefined}>
          {blocked ? blockedTitle : formatMessage({ id: "backdrop.description", defaultMessage: "Saved to Media as a new image." })}
        </ResponsiveModalDescription>
      </ResponsiveModalHeader>
      {blocked ? (
        <div className="flex min-h-0 flex-1 items-center justify-center px-4 py-5 md:px-7" role="alert">
          <EmptyState size="compact" icon={ImageOff} className="max-w-lg" data-testid={originalGone ? "backdrop-original-gone" : "backdrop-read-failed"}
            title={blockedTitle}
            description={originalGone
              ? formatMessage({ id: "backdrop.original_gone_hint", defaultMessage: "Its background can’t be changed or removed without it." })
              : backdropErrorText(readError, intl)}
            action={!originalGone && !imageGone && (
              <Button type="button" variant="outline" onClick={() => { setReadError(null); setAttempt((n) => n + 1) }}>
                <RotateCw className="size-4" aria-hidden />
                {formatMessage({ id: "backdrop.retry", defaultMessage: "Try again" })}
              </Button>
            )} />
        </div>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto px-4 pb-5 pt-2 md:px-7 lg:flex-row lg:gap-7 lg:overflow-hidden" data-vaul-no-drag>
          <div className="h-[38dvh] min-w-0 shrink-0 lg:h-auto lg:flex-1 lg:shrink">
            <BackdropPreview
              picture={state?.original ?? target}
              bare={!state}
              background={chosen && { ...chosen, width: size?.[0], height: size?.[1] }}
              settings={settings}
              hint={chosen ? undefined : framed && !start.choice && picked === undefined
                ? formatMessage({ id: "backdrop.hint_background_gone", defaultMessage: "Its background was deleted. Choose another one." })
                : formatMessage({ id: "backdrop.hint", defaultMessage: "Choose a background to see it here" })}
              onSize={keepSize}
              onBackgroundError={unreadable}
            />
          </div>
          {/* Held while it saves: the file is what the preview shows. */}
          <div inert={!!working} className="flex min-h-0 min-w-0 flex-col gap-4 lg:-mx-1 lg:w-[440px] lg:shrink-0 lg:overflow-y-auto lg:px-1">
            <BackdropPicker chosen={chosen?.ref ?? null} onChoose={choose} start={state ? start.choice : null} tabsRef={tabs} />
            <BackdropSettingsPanel settings={settings} onChange={change} backgroundSize={size} disabled={!state} />
          </div>
        </div>
      )}
      <div className={AI_FOOTER}>
        <div className="flex flex-wrap items-center justify-end gap-2">
          {framed && !blocked && (
            <Button type="button" variant="ghost" className="-ms-5 me-auto max-md:h-11" onClick={() => void run("remove")} aria-disabled={!!working}
              data-testid="backdrop-remove">
              {working === "remove" && <Loader2 className="size-4 animate-spin" aria-hidden />}
              {formatMessage({ id: "backdrop.remove", defaultMessage: "Remove background" })}
            </Button>
          )}
          {/* In the buttons' row, so the window does not jump when it comes. */}
          {error && <p role="alert" className="min-w-0 flex-1 basis-56 text-sm text-pretty text-danger" data-testid="backdrop-error">{error}</p>}
          {/* One unit: on a narrow phone Remove takes the line above, never Apply a line of its own. */}
          <div className="ms-auto flex shrink-0 gap-2">
            <Button type="button" variant="outline" className="max-md:h-11" onClick={onClose} disabled={!!working} data-testid="backdrop-cancel">
              {formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}
            </Button>
            {/* aria-disabled while it saves: the button keeps the focus for the answer. */}
            <Button type="button" variant="accent" className="max-md:h-11" onClick={() => void run("apply")} disabled={blocked || !state || !chosen}
              aria-disabled={!!working} data-testid="backdrop-apply">
              {working === "apply" && <Loader2 className="size-4 animate-spin" aria-hidden />}
              {formatMessage({ id: "backdrop.apply", defaultMessage: "Apply" })}
            </Button>
          </div>
        </div>
      </div>
    </>
  )
}
