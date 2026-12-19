"use client"

import { useRef, useState, type ReactNode } from "react"
import { Check, Copy, ExternalLink, Globe, Loader2, Lock } from "lucide-react"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import {
  ResponsiveModal,
  ResponsiveModalContent,
  ResponsiveModalDescription,
  ResponsiveModalHeader,
  ResponsiveModalTitle,
} from "@/components/ui/responsive-modal"
import type { useChatShare } from "@/hooks/useChatShare"
import { apiErrorText } from "@/lib/apiErrorText"
import { reportClientError } from "@/lib/reportClientError"
import { cn } from "@/lib/utils"

type Access = "private" | "public"

interface Props {
  open: boolean
  onOpenChange: (open: boolean) => void
  share: ReturnType<typeof useChatShare>
}

/** One of the two: its icon, what it is and who reads the chat then. */
function AccessOption({ icon, label, hint, checked, busy, onSelect, inputRef }: {
  icon: ReactNode
  label: string
  hint: string
  checked: boolean
  busy: boolean
  onSelect: () => void
  inputRef: React.Ref<HTMLInputElement>
}) {
  return (
    <label
      className={cn(
        "flex min-h-16 cursor-pointer items-center gap-3 rounded-xl border px-4 py-3 transition-colors has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring",
        checked ? "border-ink bg-panel" : "border-line2 hover:border-faint2",
      )}
    >
      <span className="text-ink [&_svg]:size-5" aria-hidden>{icon}</span>
      <span className="flex min-w-0 flex-1 flex-col">
        <span className="text-sm font-medium text-ink">{label}</span>
        <span className="text-pretty text-[13px] text-dim">{hint}</span>
      </span>
      {busy && <Loader2 className="size-4 animate-spin text-dim" aria-hidden />}
      <input
        ref={inputRef}
        type="radio"
        name="share-chat-access"
        checked={checked}
        onChange={onSelect}
        className={cn("size-4 shrink-0 accent-ink outline-none", busy && "sr-only")}
      />
    </label>
  )
}

/**
 * Who reads a chat: only its owner, or anyone with its link. Public makes the link at once;
 * back to Private asks first, as it ends the link for good.
 */
export function ShareChatDialog({ open, onOpenChange, share }: Props) {
  const intl = useIntl()
  const { link, failed, busy, setPublic, retry } = share
  // The choice on its way to the server, or Private waiting for its confirm.
  const [going, setGoing] = useState<Access | null>(null)
  const [confirming, setConfirming] = useState(false)
  const [copied, setCopied] = useState(false)
  const body = useRef<HTMLDivElement>(null)
  const privateRadio = useRef<HTMLInputElement>(null)
  const publicRadio = useRef<HTMLInputElement>(null)

  const now: Access = link ? "public" : "private"
  const chosen: Access = going ?? (confirming && link ? "private" : now)

  const change = (next: boolean) => {
    if (!next) {
      setConfirming(false)
      setCopied(false)
    }
    onOpenChange(next)
  }

  const go = async (next: Access) => {
    if (busy || going) return
    setGoing(next)
    setCopied(false)
    try {
      await setPublic(next === "public")
    } catch (error) {
      toast.error(
        intl.formatMessage({ id: "share_chat.failed", defaultMessage: "Couldn't change who can see this chat" }),
        { description: apiErrorText(error, intl) },
      )
      reportClientError("Change chat share link", error)
    } finally {
      setGoing(null)
      setConfirming(false)
    }
  }

  const pickPublic = () => {
    if (busy || going) return
    if (link) setConfirming(false)
    else void go("public")
  }
  const pickPrivate = () => {
    if (!busy && !going && link) setConfirming(true)
  }
  const makePrivate = () => {
    // The button goes with the link: the choice it made takes the focus.
    privateRadio.current?.focus()
    void go("private")
  }
  const keepPublic = () => {
    setConfirming(false)
    publicRadio.current?.focus()
  }

  const copy = async () => {
    if (!link) return
    try {
      await navigator.clipboard.writeText(link.url)
    } catch {
      // The browser refused the clipboard: the link stays in its field, selectable by hand. Nothing to report.
      setCopied(false)
      toast.error(intl.formatMessage({
        id: "share_chat.copy_failed",
        defaultMessage: "Couldn't copy the link. Select it in the field and copy it.",
      }))
      return
    }
    setCopied(true)
    toast.success(intl.formatMessage({ id: "share_chat.copied", defaultMessage: "Link copied" }))
  }

  const again = () => {
    body.current?.focus()
    void retry()
  }

  const content = () => {
    if (link === undefined && failed) {
      return (
        <div className="flex flex-col items-start gap-3 rounded-xl border border-line2 px-4 py-4" role="alert">
          <p className="text-sm text-ink">
            {intl.formatMessage({ id: "share_chat.load_failed", defaultMessage: "Couldn't load who can see this chat." })}
          </p>
          <Button type="button" variant="outline" size="sm" onClick={again}>
            {intl.formatMessage({ id: "share_chat.retry", defaultMessage: "Try again" })}
          </Button>
        </div>
      )
    }
    if (link === undefined) {
      return (
        <div
          role="status"
          aria-label={intl.formatMessage({ id: "share_chat.loading", defaultMessage: "Loading" })}
          className="flex flex-col gap-2"
        >
          <span className="h-16 animate-pulse rounded-xl bg-muted" />
          <span className="h-16 animate-pulse rounded-xl bg-muted" />
        </div>
      )
    }
    return (
      <>
        <fieldset className="flex min-w-0 flex-col gap-2" aria-busy={!!going || undefined}>
          <legend className="sr-only">
            {intl.formatMessage({ id: "share_chat.legend", defaultMessage: "Who can see this chat" })}
          </legend>
          <AccessOption
            icon={<Lock />}
            label={intl.formatMessage({ id: "share_chat.private", defaultMessage: "Private" })}
            hint={intl.formatMessage({ id: "share_chat.private_hint", defaultMessage: "Only you can see this chat" })}
            checked={chosen === "private"}
            busy={going === "private"}
            onSelect={pickPrivate}
            inputRef={privateRadio}
          />
          <AccessOption
            icon={<Globe />}
            label={intl.formatMessage({ id: "share_chat.public", defaultMessage: "Public" })}
            hint={intl.formatMessage({ id: "share_chat.public_hint", defaultMessage: "Anyone with the link can read it" })}
            checked={chosen === "public"}
            busy={going === "public"}
            onSelect={pickPublic}
            inputRef={publicRadio}
          />
        </fieldset>

        {confirming && link && !going ? (
          <div data-testid="share-chat-confirm" className="flex flex-col gap-3">
            <p role="alert" className="text-pretty text-sm text-ink">
              {intl.formatMessage({
                id: "share_chat.private_warning",
                defaultMessage: "This chat is still public. Once it is private, this link stops working for good.",
              })}
            </p>
            <div className="flex flex-wrap gap-2">
              <Button type="button" variant="destructive" onClick={makePrivate} className="max-sm:h-11 max-sm:flex-1">
                {intl.formatMessage({ id: "share_chat.make_private", defaultMessage: "Make private" })}
              </Button>
              <Button type="button" variant="outline" onClick={keepPublic} className="max-sm:h-11 max-sm:flex-1">
                {intl.formatMessage({ id: "share_chat.keep_public", defaultMessage: "Keep public" })}
              </Button>
            </div>
          </div>
        ) : (
          <>
            {link && !going && (
              <div className="flex flex-col gap-1.5">
                <label htmlFor="share-chat-url" className="text-sm font-medium text-ink">
                  {intl.formatMessage({ id: "share_chat.url_label", defaultMessage: "Chat link" })}
                </label>
                <div className="flex flex-wrap items-center gap-2">
                  <input
                    id="share-chat-url"
                    readOnly
                    value={link.url}
                    onFocus={(e) => e.currentTarget.select()}
                    className="ph-no-capture h-10 min-w-0 text-ellipsis flex-1 basis-full rounded-lg border border-input bg-background px-3 text-base text-ink outline-none focus-visible:ring-2 focus-visible:ring-ring sm:basis-0 sm:text-sm"
                  />
                  <Button type="button" variant="accent" onClick={() => { void copy() }} className="max-sm:h-11 max-sm:flex-1">
                    {copied ? <Check aria-hidden /> : <Copy aria-hidden />}
                    {intl.formatMessage({ id: "share_chat.copy", defaultMessage: "Copy" })}
                  </Button>
                  <Button asChild variant="outline" className="max-sm:h-11 max-sm:flex-1">
                    <a href={link.url} target="_blank" rel="noopener noreferrer">
                      <ExternalLink aria-hidden />
                      {intl.formatMessage({ id: "share_chat.open", defaultMessage: "Open" })}
                    </a>
                  </Button>
                </div>
              </div>
            )}
            <p className="text-pretty text-[13px] text-dim">
              {intl.formatMessage({
                id: "share_chat.what_is_seen",
                defaultMessage: "A link shows all messages, media and posts, new ones too.",
              })}
            </p>
          </>
        )}
      </>
    )
  }

  return (
    <ResponsiveModal open={open} onOpenChange={change} variant="dialog">
      <ResponsiveModalContent data-testid="share-chat-dialog" className="sm:max-w-md" classNameWrapperMobile="px-4">
        <div ref={body} tabIndex={-1} className="flex flex-col gap-4 outline-none sm:p-6">
          <ResponsiveModalHeader className="max-sm:px-0 max-sm:pb-0">
            <ResponsiveModalTitle>
              {intl.formatMessage({ id: "share_chat.title", defaultMessage: "Share this chat" })}
            </ResponsiveModalTitle>
            <ResponsiveModalDescription className="sr-only">
              {intl.formatMessage({ id: "share_chat.description", defaultMessage: "Choose who can see this chat" })}
            </ResponsiveModalDescription>
          </ResponsiveModalHeader>
          {content()}
        </div>
      </ResponsiveModalContent>
    </ResponsiveModal>
  )
}
