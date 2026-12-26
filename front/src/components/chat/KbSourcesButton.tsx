"use client"

import { useState } from "react"
import { BookOpen, ExternalLink, Globe } from "lucide-react"
import { FormattedMessage, useIntl } from "react-intl"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import { cn } from "@/lib/utils"
import type { KbSourceRef } from "@/types/session"

function hostOf(url: string | null): string | null {
  if (!url) return null
  try {
    return new URL(url).hostname.replace(/^www\./, "")
  } catch {
    return null
  }
}

function faviconUrl(url: string | null): string | null {
  const host = hostOf(url)
  return host ? `https://www.google.com/s2/favicons?domain=${host}&sz=64` : null
}

/** Site favicon with a globe fallback when missing or it fails to load. */
function Favicon({ url, className }: { url: string | null; className?: string }) {
  const src = faviconUrl(url)
  const [failed, setFailed] = useState(false)
  if (!src || failed) {
    return (
      <span
        className={cn(
          "inline-flex items-center justify-center bg-muted text-muted-foreground",
          className,
        )}
      >
        <Globe className="size-3" />
      </span>
    )
  }
  return (
    // eslint-disable-next-line @next/next/no-img-element
    <img
      src={src}
      alt=""
      loading="lazy"
      referrerPolicy="no-referrer"
      onError={() => setFailed(true)}
      className={cn("object-cover bg-card", className)}
    />
  )
}

/**
 * "Sources" pill shown under an assistant answer that cited sources (web
 * search). Mirrors the Perplexity/ChatGPT pattern: stacked favicons + count, and a
 * right-side drawer listing each source (title, site, tags, link).
 */
export function KbSourcesButton({ sources }: { sources: KbSourceRef[] }) {
  const [open, setOpen] = useState(false)
  const intl = useIntl()
  if (sources.length === 0) return null
  const untitled = intl.formatMessage({ id: "chat.kb_sources.untitled", defaultMessage: "Untitled source" })

  const preview = sources.slice(0, 3)

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="tap-target mt-1 inline-flex items-center gap-2 rounded-lg border border-line2 bg-panel px-2.5 py-1.5 transition-colors cursor-pointer hover:border-spot-text hover:bg-spot-text/[0.05]"
      >
        <span className="flex items-center">
          {preview.map((s, i) => (
            <Favicon
              key={s.sourceId}
              url={s.url}
              className={cn(
                "size-5 border border-line2 bg-background",
                i > 0 && "-ml-2",
              )}
            />
          ))}
        </span>
        <span className="text-[11px] text-dim">
          <FormattedMessage
            id="chat.kb_sources.count"
            defaultMessage="{count, plural, one {# source} other {# sources}}"
            values={{ count: sources.length }}
          />
        </span>
      </button>

      <Sheet open={open} onOpenChange={setOpen}>
        <SheetContent
          side="right"
          className="w-full sm:max-w-md flex flex-col gap-0 overflow-y-auto"
        >
          <SheetHeader>
            <SheetTitle className="flex items-center gap-2">
              <BookOpen className="size-5" />
              <FormattedMessage id="chat.kb_sources.title" defaultMessage="Sources" />
            </SheetTitle>
            <SheetDescription>
              <FormattedMessage id="chat.kb_sources.description" defaultMessage="Sources used for this answer." />
            </SheetDescription>
          </SheetHeader>

          <div className="mt-5 space-y-2">
            {sources.map((s) => {
              const host = hostOf(s.url)
              const inner = (
                <>
                  <Favicon
                    url={s.url}
                    className="size-6 rounded shrink-0 mt-0.5"
                  />
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-medium break-words">
                      {s.title || host || untitled}
                    </p>
                    {host && (
                      <p className="text-xs text-muted-foreground truncate">
                        {host}
                      </p>
                    )}
                  </div>
                  {s.url && (
                    <ExternalLink className="size-3.5 text-muted-foreground shrink-0 mt-0.5" />
                  )}
                </>
              )
              return s.url ? (
                <a
                  key={s.sourceId}
                  href={s.url}
                  target="_blank"
                  rel="noopener noreferrer nofollow"
                  className="flex items-start gap-3 rounded-lg border border-border p-3 transition-colors hover:border-spot-text/40 hover:bg-muted/40"
                >
                  {inner}
                </a>
              ) : (
                <div
                  key={s.sourceId}
                  className="flex items-start gap-3 rounded-lg border border-border p-3"
                >
                  {inner}
                </div>
              )
            })}
          </div>
        </SheetContent>
      </Sheet>
    </>
  )
}
