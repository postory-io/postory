import type { Metadata } from "next"

import { SITE_URL } from "@/edition/site"

import { atHandle } from "./platformNames"
import { sharePreview } from "./shareCard"

interface PreviewAccount {
  platform?: string | null
  handle?: string | null
  display_name?: string | null
  handle_prefix?: string
  parts: readonly { text: string }[]
}

/** What a messenger shows of a shared post's link beside its picture: whose post it is and how it opens. */
export function postPreviewMetadata(label: string, path: string, accounts: readonly PreviewAccount[]): Metadata {
  const [first] = accounts
  const who = first?.platform ? atHandle(first.handle, first.platform, first.display_name, first.handle_prefix) : ""
  const title = who ? `${label}: ${who}` : label
  const text = first?.parts.find((p) => p.text.trim())?.text.replace(/\s+/g, " ").trim() ?? ""
  const description = text.length > 160 ? `${text.slice(0, 159).trimEnd()}…` : text || "Shared from Postory"
  return { title, description, ...sharePreview({ title, description, url: `${SITE_URL}${path}`, image: null }) }
}
