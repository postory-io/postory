"use client"

import { useState } from "react"
import { useIntl } from "react-intl"
import { ChevronRight } from "lucide-react"
import { cn } from "@/lib/utils"
import { Hint } from "@/components/ui/tooltip"
import type { ChatDocumentText } from "@/services/chatAttachments"
import { DocumentFormatIcon } from "./DocumentFormatIcon"
import type { ChatDocument } from "@/types/session"

interface MessageDocumentsProps {
  documents: ChatDocument[]
  /** Reads a document's text on its first open (the chat's owner: `getChatDocumentText`); absent, no toggle. */
  load?: (id: string) => Promise<ChatDocumentText>
}

/**
 * A user message's documents, right-aligned above its words: one row each — its name and a PDF's
 * pages — that opens to the text the server read from it, as the agent reads it. Closed by default; read once, on
 * the first open. An expired one says so, its text gone.
 */
export function MessageDocuments({ documents, load }: MessageDocumentsProps) {
  if (documents.length === 0) return null
  return (
    <ul data-testid="message-documents" className="flex flex-col items-end gap-1">
      {documents.map((doc) => <DocumentRow key={doc.id} doc={doc} load={load} />)}
    </ul>
  )
}

function DocumentRow({ doc, load }: { doc: ChatDocument; load?: MessageDocumentsProps["load"] }) {
  const intl = useIntl()
  const [open, setOpen] = useState(false)
  const [text, setText] = useState<string | null>(null)
  const [state, setState] = useState<"idle" | "loading" | "failed">("idle")

  const read = () => {
    if (!load) return
    setState("loading")
    load(doc.id).then((got) => { setText(got.text); setState("idle") }, (error: unknown) => {
      setState("failed")
      console.error("[chat] document text load failed", error) // reaches product analytics (ErrorReporter)
    })
  }
  const toggle = () => {
    if (!open && text === null && state !== "loading") read()
    setOpen(!open)
  }
  const pages = doc.pages
    ? intl.formatMessage({ id: "chat.document.pages", defaultMessage: "{pages, plural, one {# page} other {# pages}}" }, { pages: doc.pages })
    : null
  const openable = !!load && !doc.expired

  return (
    <li data-testid="message-document" className="flex w-full flex-col items-end gap-1">
      <div className="flex max-w-full min-w-0 items-center gap-2.5 rounded-xl border border-border/60 bg-background-secondary/50 py-1.5 pr-3 pl-2 text-[12.5px] text-dim">
        <DocumentFormatIcon name={doc.name} className="h-9 w-[29px]" />
        <div className="flex min-w-0 flex-col">
          <Hint content={doc.name} clipped><span className="min-w-0 truncate font-medium text-ink">{doc.name}</span></Hint>
          <span className="flex min-w-0 items-center gap-1 text-[11.5px] text-faint">
            {pages && <span className="shrink-0">{pages}</span>}
            {doc.expired && (
              <span className="shrink-0">{pages && "· "}{intl.formatMessage({ id: "chat.document.expired", defaultMessage: "Expired" })}</span>
            )}
          </span>
        </div>
        {openable && (
          <button
            type="button"
            onClick={toggle}
            aria-expanded={open}
            className="tap-target group ml-1 flex shrink-0 cursor-pointer items-center gap-0.5 self-center rounded-sm text-faint hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {open
              ? intl.formatMessage({ id: "chat.document.hide", defaultMessage: "Hide the text" })
              : intl.formatMessage({ id: "chat.document.show", defaultMessage: "Show the text we read" })}
            <ChevronRight aria-hidden className={cn("size-3.5 shrink-0 transition-transform duration-200", open && "rotate-90")} />
          </button>
        )}
      </div>
      {open && openable && (
        <div data-testid="message-document-text" className="mb-1 w-full min-w-0 max-h-96 overflow-y-auto rounded-xl border border-border/50 bg-background-secondary/50 px-3 py-2 text-xs whitespace-pre-wrap [overflow-wrap:anywhere] text-muted-foreground">
          {state === "loading" && <p className="shimmer-text">{intl.formatMessage({ id: "chat.document.loading", defaultMessage: "Loading..." })}</p>}
          {state === "failed" && (
            <p className="text-block-text">
              {intl.formatMessage({ id: "chat.document.failed", defaultMessage: "Couldn't load the text." })}{" "}
              <button type="button" onClick={read} className="tap-target cursor-pointer underline underline-offset-2">
                {intl.formatMessage({ id: "chat.document.retry", defaultMessage: "Try again" })}
              </button>
            </p>
          )}
          {text !== null && state !== "loading" && text}
        </div>
      )}
    </li>
  )
}
