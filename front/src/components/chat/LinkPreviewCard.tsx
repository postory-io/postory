"use client"

import { useEffect, useState, type ReactNode } from "react"
import { fetchLinkPreview, type LinkPreviewData } from "@/services/link-preview"
import { ExternalLink } from "lucide-react"
import { mediaKindOf } from "./chatMediaPolicy"

const URL_REGEX = /https?:\/\/[^\s<>"'\]]+/g

/**
 * Cut a URL candidate the way the backend's `extract_url` + `find_url` do
 * (back/app/agents/tools/link_tools/shared.py): a ')' stays only when it
 * closes a '(' inside the URL (`/wiki/Bun_(software)`), the first unbalanced
 * one ends it (`(see https://a.io/x)`), and trailing sentence punctuation goes.
 */
function trimUrl(candidate: string): string {
  let depth = 0
  let end = candidate.length
  for (let i = 0; i < candidate.length; i++) {
    const char = candidate[i]
    if (char === "(") depth++
    else if (char === ")") {
      if (depth === 0) { end = i; break }
      depth--
    }
  }
  return candidate.slice(0, end).replace(/[.,;:!?]+$/, "")
}

/** Extract all URLs from a text string. */
export function extractUrls(text: string): string[] {
  return Array.from(text.matchAll(URL_REGEX), (m) => trimUrl(m[0])).filter(
    (url) => /^https?:\/\/./.test(url),
  )
}

/**
 * A host the server's `/api/link-preview` can fetch: not a loopback, private,
 * link-local or `.local`-style name. It refuses those (url_safety) with a 400 into
 * the console — a page shared from `127.0.0.1` in a chat bubble.
 */
export function isPublicUrl(url: string): boolean {
  let host: string
  try { host = new URL(url).hostname.toLowerCase().replace(/^\[|\]$/g, "") } catch { return false }
  if (!host.includes(".") && !host.includes(":")) return false // localhost, intranet names
  if (/\.(localhost|local|internal|lan|home|test|invalid)$/.test(host)) return false
  const v4 = host.match(/^(\d+)\.(\d+)\.\d+\.\d+$/)
  if (v4) {
    const [a, b] = [Number(v4[1]), Number(v4[2])]
    return !(a === 0 || a === 10 || a === 127 || a >= 224 || (a === 169 && b === 254)
      || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168) || (a === 100 && b >= 64 && b <= 127))
  }
  if (host.includes(":")) return !/^(::1?$|f[cd]|fe[89ab]|::ffff:)/.test(host)
  return true
}

function PreviewCard({ data }: { data: LinkPreviewData }) {
  const [imgError, setImgError] = useState(false)
  const [faviconError, setFaviconError] = useState(false)
  const hostname = (() => {
    try { return new URL(data.url).hostname.replace(/^www\./, "") } catch { return "" }
  })()
  const domain = data.siteName || hostname

  return (
    <a
      href={data.url}
      target="_blank"
      rel="noopener noreferrer"
      className="block overflow-hidden border border-line2 bg-background hover:border-spot-text transition-colors w-[300px] max-w-full no-underline group"
    >
      {data.image && !imgError && (
        <div className="relative w-full h-42 bg-muted overflow-hidden">
          <img
            src={data.image}
            alt=""
            referrerPolicy="no-referrer"
            className="size-full object-cover"
            onError={() => setImgError(true)}
          />
        </div>
      )}
      <div className="flex flex-col gap-1 px-3 py-2.5">
        <div className="flex items-center gap-1.5 text-[11px] text-faint">
          {data.favicon && !faviconError && (
            <img
              src={data.favicon}
              alt=""
              referrerPolicy="no-referrer"
              className="size-3.5 rounded-sm"
              onError={() => setFaviconError(true)}
            />
          )}
          <span className="truncate">{domain}</span>
          <ExternalLink className="size-3 shrink-0 opacity-0 group-hover:opacity-100 transition-opacity" />
        </div>
        {data.title && (
          <p className="text-sm font-semibold text-foreground line-clamp-2 leading-snug">
            {data.title}
          </p>
        )}
        {data.description && (
          <p className="text-xs text-muted-foreground line-clamp-2 leading-relaxed">
            {data.description}
          </p>
        )}
      </div>
    </a>
  )
}

interface LinkPreviewsProps {
  text: string
  /** Shown once no card came (a private host, a page with no preview): a shared page's title and host. */
  fallback?: ReactNode
}

export function LinkPreviews({ text, fallback = null }: LinkPreviewsProps) {
  const [previews, setPreviews] = useState<LinkPreviewData[]>([])
  const [settled, setSettled] = useState(false)
  // A direct image, video or audio file shows as itself instead (`PastedFiles`).
  const urls = extractUrls(text).filter((url) => isPublicUrl(url) && !mediaKindOf(url))

  useEffect(() => {
    if (urls.length === 0) return

    let cancelled = false
    const unique = [...new Set(urls)].slice(0, 3)

    Promise.all(unique.map((u) => fetchLinkPreview(u))).then((results) => {
      if (cancelled) return
      setPreviews(results.filter((r): r is LinkPreviewData => r !== null))
      setSettled(true)
    })

    return () => { cancelled = true }
  }, [text])

  if (previews.length === 0) return urls.length === 0 || settled ? fallback : null

  return (
    // A row while the cards fit side by side, wrapping to a column when they do not.
    <div className="mt-3.5 flex flex-wrap items-start gap-2">
      {previews.map((p) => (
        <PreviewCard key={p.url} data={p} />
      ))}
    </div>
  )
}
