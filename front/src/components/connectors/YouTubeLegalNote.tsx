"use client"

import type { ReactNode } from "react"
import { useIntl } from "react-intl"

/** A link in a note's line. */
const link = (href: string) => function NoteLink(chunks: ReactNode) {
  return (
    <a key={href} href={href} target="_blank" rel="noopener noreferrer" className="underline underline-offset-2 hover:text-foreground">
      {chunks}
    </a>
  )
}
const terms = link("https://www.youtube.com/t/terms")
const privacy = link("https://policies.google.com/privacy")
const LINE = "text-xs leading-snug text-muted-foreground"

/** The connect drawer's line: YouTube's terms and Google's privacy policy (YouTube API Developer Policies III.A). */
export function YouTubeConnectNote() {
  const intl = useIntl()
  return (
    <p className={LINE}>
      {intl.formatMessage({
        id: "connectors.drawer.youtube.legal",
        defaultMessage:
          "By connecting, you agree to the <terms>YouTube Terms of Service</terms>. See the <privacy>Google Privacy Policy</privacy>.",
      }, { terms, privacy })}
    </p>
  )
}

/** The composer's line under a YouTube account's settings: the same, and what becomes the description (III.C.4). */
export function YouTubeSettingsNote() {
  const intl = useIntl()
  return (
    <p className={LINE}>
      {intl.formatMessage({
        id: "posts.platform_settings.youtube_note",
        defaultMessage:
          "The post text is the video's description. By publishing, you agree to the <terms>YouTube Terms of Service</terms>. See the <privacy>Google Privacy Policy</privacy>.",
      }, { terms, privacy })}
    </p>
  )
}
