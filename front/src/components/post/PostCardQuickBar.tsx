"use client"

import { useState, type MouseEvent, type ReactNode } from "react"
import { Check, Copy } from "lucide-react"
import { useIntl, type IntlShape } from "react-intl"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Hint } from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"
import type { PostCardQuickAction } from "@/components/post/postCardActions"

/**
 * A post card's quick buttons, bottom-left, in the model's order
 * (`postCardActions`: Add media · Recreate · Format · Copy · Add post/comment) — each
 * surface hands its own control per action, the bar draws them in that order.
 * 32px, 44px on a touch screen (on a phone 44 high and closer together, Media by its icon and count, so all five stay on
 * one row); every one says what it does on hover.
 */
export function PostCardQuickBar({
  order,
  slots,
  className,
}: {
  order: readonly PostCardQuickAction[]
  slots: Partial<Record<PostCardQuickAction, ReactNode>>
  className?: string
}) {
  const shown = order.filter((key) => slots[key])
  if (shown.length === 0) return null
  return (
    <div
      data-testid="post-card-quick-bar"
      className={cn(
        "flex min-w-0 flex-wrap items-center gap-1",
        "pointer-coarse:[&_button]:min-h-11 pointer-coarse:[&_button]:min-w-11",
        "max-sm:gap-0 max-sm:pointer-coarse:[&_button]:min-w-9 max-sm:[&_[data-media-label]]:sr-only",
        // A tablet's list stands in two columns, each about a phone wide.
        "md:pointer-coarse:gap-0 md:pointer-coarse:[&_button]:min-w-9",
        className,
      )}
    >
      {shown.map((key) => (
        <span key={key} data-quick={key} className="inline-flex">
          {slots[key]}
        </span>
      ))}
    </div>
  )
}

/** One quick button: an icon (and a word where it has one), its name on hover. */
export function QuickButton({
  icon,
  label,
  text,
  onClick,
  disabled,
  hint,
  testId,
}: {
  icon: ReactNode
  /** Its name: the hover and the screen reader's. */
  label: string
  /** A word beside the icon (Add media). */
  text?: ReactNode
  onClick: (e: MouseEvent<HTMLButtonElement>) => void
  disabled?: boolean
  /** Why it is off, in place of its name. */
  hint?: string | null
  testId?: string
}) {
  return (
    <Hint content={hint ?? label}>
      <Button
        type="button"
        variant="ghost"
        size={text ? "sm" : "icon-sm"}
        aria-label={label}
        data-testid={testId}
        disabled={disabled}
        onClick={(e) => {
          e.stopPropagation()
          onClick(e)
        }}
        className={cn("text-muted-foreground hover:text-foreground", text && "h-8 gap-1 px-1.5 text-xs has-[>svg]:px-1.5")}
      >
        {icon}
        {text}
      </Button>
    </Hint>
  )
}

/** Copy: the text shown, to the clipboard; "Copied!" for two seconds. `text` as a function is read at the click (a buffer still being typed). */
export function CopyTextButton({ text }: { text: string | (() => string) }) {
  const { formatMessage } = useIntl()
  const [copied, setCopied] = useState(false)
  const label = copied
    ? formatMessage({ id: "post_studio.actions.copied", defaultMessage: "Copied!" })
    : formatMessage({ id: "post_studio.actions.copy", defaultMessage: "Copy text" })
  return (
    <QuickButton
      testId="post-card-copy"
      icon={copied ? <Check className="size-4" /> : <Copy className="size-4" />}
      label={label}
      // Copying reads the text shown: a running turn is no reason to block it.
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(typeof text === "function" ? text() : text)
          setCopied(true)
          setTimeout(() => setCopied(false), 2000)
        } catch {
          toast.error(formatMessage({ id: "posts.card.copy_failed", defaultMessage: "Couldn't copy the text" }))
        }
      }}
    />
  )
}

/** "Add post" in the composer's words for this card's network (`addPartMode`). */
export function addPartLabel(intl: Pick<IntlShape, "formatMessage">, mode: "thread" | "comment" | "mixed"): string {
  return mode === "comment"
    ? intl.formatMessage({ id: "composer.editor.add_comment_part", defaultMessage: "Add comment" })
    : mode === "mixed"
      ? intl.formatMessage({ id: "composer.editor.add_post_or_comment", defaultMessage: "Add comment / post" })
      : intl.formatMessage({ id: "composer.editor.add_to_thread", defaultMessage: "Add post to thread" })
}
