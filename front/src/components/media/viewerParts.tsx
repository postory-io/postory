"use client"

import { Check, Copy } from "lucide-react"
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"

/** One fact in the viewer's details: its name on the left, the value beside it. Inside a `ViewerFacts`. */
export function ViewerRow({ label, children, testId }: { label: string; children: ReactNode; testId?: string }) {
  return (
    <div className="grid grid-cols-[7rem_minmax(0,1fr)] gap-3 py-2 text-sm" data-testid={testId}>
      <dt className="text-dim">{label}</dt>
      <dd className="min-w-0 [overflow-wrap:anywhere]">{children}</dd>
    </div>
  )
}

/** The facts list: hairlines between the rows. */
export function ViewerFacts({ children, testId }: { children: ReactNode; testId?: string }) {
  return <dl className="divide-y divide-line2/60" data-testid={testId}>{children}</dl>
}

/** A titled group in the details ("Used in"): its heading, then what it holds. */
export function ViewerSection({ title, children, testId }: { title: ReactNode; children: ReactNode; testId?: string }) {
  return (
    <section className="flex min-w-0 flex-col gap-1.5" data-testid={testId}>
      <h3 className="text-sm font-medium">{title}</h3>
      {children}
    </section>
  )
}

/**
 * A prompt in the viewer's details, the one look every viewer uses: its heading with Copy, the words in a soft box —
 * a long one folded to a few lines with Show more, open in full in the panel (which scrolls), never in a box of its
 * own to scroll or drag.
 */
export function ViewerPrompt({ text, label, note, testId }: { text: string; label: string; note?: ReactNode; testId: string }) {
  const intl = useIntl()
  const [copied, setCopied] = useState(false)
  const [open, setOpen] = useState(false)
  const [long, setLong] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  // Folded only when it is longer than the fold: a short prompt has no Show more.
  useLayoutEffect(() => {
    const el = box.current
    if (!el || open) return
    setLong(el.scrollHeight > el.clientHeight + 1)
  }, [text, open])
  useEffect(() => {
    if (!copied) return
    const timer = setTimeout(() => setCopied(false), 1600)
    return () => clearTimeout(timer)
  }, [copied])
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text)
      setCopied(true)
    } catch {
      toast.error(intl.formatMessage({ id: "chat.image.copy_failed", defaultMessage: "Couldn't copy the prompt" }))
    }
  }
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-medium">{label}</h3>
        <Button type="button" variant="ghost" size="sm" className="-mr-2 h-7 text-dim hover:text-ink max-md:h-11" onClick={() => void copy()} data-testid={`${testId}-copy`}>
          {copied ? <Check className="size-3.5 text-spot-text" aria-hidden /> : <Copy className="size-3.5" aria-hidden />}
          {copied
            ? intl.formatMessage({ id: "chat.image.copied", defaultMessage: "Copied" })
            : intl.formatMessage({ id: "chat.image.copy", defaultMessage: "Copy" })}
        </Button>
      </div>
      {note}
      <div className="rounded-lg bg-seg-track px-3 py-2.5 text-sm leading-relaxed">
        <div ref={box} data-testid={testId} className={cn("whitespace-pre-wrap [overflow-wrap:anywhere]", !open && "line-clamp-[8]")}>{text}</div>
        {(long || open) && (
          <button type="button" onClick={() => setOpen(!open)} data-testid={`${testId}-more`}
            className="tap-target mt-1 rounded-sm text-xs font-medium text-spot-text underline-offset-2 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring">
            {open
              ? intl.formatMessage({ id: "media_library.prompt_less", defaultMessage: "Show less" })
              : intl.formatMessage({ id: "media_library.prompt_more", defaultMessage: "Show more" })}
          </button>
        )}
      </div>
    </div>
  )
}
