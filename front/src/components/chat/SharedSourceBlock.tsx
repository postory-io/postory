"use client"

import { useContext } from "react"
import { IntlContext } from "react-intl"
import { FileText, Globe } from "lucide-react"

import type { SharedSource } from "@/types/session"
import { LinkPreviews } from "./LinkPreviewCard"

function hostOf(url: string): string {
  try {
    return new URL(url).host.replace(/^www\./, "")
  } catch {
    return url
  }
}

/** The source's title and its host as a link to the page it came from. */
function SourceLine({ source, label }: { source: SharedSource; label: string }) {
  return (
    <div data-testid="shared-source-line" className="flex min-w-0 items-start gap-2 text-[12px] leading-snug text-dim">
      <Globe aria-hidden className="mt-0.5 size-3.5 shrink-0" />
      <div className="flex min-w-0 flex-col">
        {source.title && <span className="truncate text-[13px] font-medium text-ink">{source.title}</span>}
        <a href={source.url} target="_blank" rel="noopener noreferrer" className="truncate hover:text-spot-text hover:underline">
          {label}
        </a>
      </div>
    </div>
  )
}

/**
 * The page or selection a user shared from Chrome, under their words in the chat
 * rendered from the message's `capture`, never parsed out of its
 * text: a page is its link card (its title and host when the card has nothing), a
 * selection its quoted text and where it came from.
 */
export function SharedSourceBlock({ source }: { source: SharedSource }) {
  const intl = useContext(IntlContext)
  const host = hostOf(source.url)
  const label = intl
    ? intl.formatMessage({ id: "chat.message.source_from", defaultMessage: "from {host}" }, { host })
    : `from ${host}`
  if (source.kind === "page") {
    return (
      <div data-testid="shared-source">
        <LinkPreviews text={source.url} fallback={<div className="mt-2"><SourceLine source={source} label={host} /></div>} />
      </div>
    )
  }
  if (source.kind === "post") {
    // The user's own post the Create image / Create video window sent with the ask: no link.
    const yourPost = intl ? intl.formatMessage({ id: "chat.message.source_post", defaultMessage: "Your post" }) : "Your post"
    return (
      <figure data-testid="shared-source" data-kind="post" className="m-0 mt-2 flex min-w-0 flex-col gap-1.5">
        <figcaption className="flex items-center gap-2 text-[12px] leading-snug text-dim">
          <FileText aria-hidden className="size-3.5 shrink-0" />
          {yourPost}
        </figcaption>
        <blockquote
          data-testid="shared-source-quote"
          className="m-0 max-h-40 overflow-y-auto whitespace-pre-wrap border-l-2 border-line2 pl-3 text-sm text-ink [overflow-wrap:anywhere]"
        >
          {source.text}
        </blockquote>
      </figure>
    )
  }
  return (
    <figure data-testid="shared-source" className="m-0 mt-2 flex min-w-0 flex-col gap-1.5">
      <blockquote
        data-testid="shared-source-quote"
        className="m-0 max-h-40 overflow-y-auto whitespace-pre-wrap border-l-2 border-line2 pl-3 text-sm text-ink [overflow-wrap:anywhere]"
      >
        {source.text}
      </blockquote>
      <figcaption>
        <SourceLine source={source} label={label} />
      </figcaption>
    </figure>
  )
}
