"use client"

import { Zap } from "lucide-react"
import { useIntl } from "react-intl"
import { autoPlugReason } from "@/components/post/autoPlug"
import { cn } from "@/lib/utils"
import type { AutoPlugRun } from "@/types/post"

/**
 * One delivery's Auto-plug in a line: "Auto-plug · 3/10 likes" while it
 * watches, "Auto-plug sent" (the reply's link, "reposted"), "not reached", or
 * "failed: <reason>". A canceled run (the plug removed, the post deleted)
 * and one whose post was deleted from the platform after it ran show nothing.
 */
export function AutoPlugChip({ run, handle, className }: { run: AutoPlugRun; handle?: string | null; className?: string }) {
  const { formatMessage, formatNumber } = useIntl()
  if (run.status === "canceled" || run.deleted) return null
  const likes = formatNumber(run.likesAtFire ?? run.likes ?? 0)
  const min = formatNumber(run.minLikes ?? 0)
  const count = run.minLikes ?? 0
  const failed = run.status === "failed"
  let text: string
  if (run.status === "fired") {
    text = formatMessage({ id: "auto_plug.chip.sent", defaultMessage: "Auto-plug sent" })
  } else if (run.status === "not_reached") {
    text = formatMessage(
      { id: "auto_plug.chip.not_reached", defaultMessage: "Auto-plug · {likes}/{min} {count, plural, one {like} other {likes}}, not reached" },
      { likes, min, count },
    )
  } else if (failed) {
    text = formatMessage(
      { id: "auto_plug.chip.failed", defaultMessage: "Auto-plug failed: {reason}" },
      { reason: autoPlugReason(run.errorCode, formatMessage) },
    )
  } else {
    text = formatMessage(
      { id: "auto_plug.chip.watching", defaultMessage: "Auto-plug · {likes}/{min} {count, plural, one {like} other {likes}}" },
      { likes, min, count },
    )
  }
  return (
    <span
      data-testid="auto-plug-chip"
      data-status={run.status}
      className={cn(
        "inline-flex max-w-full min-w-0 items-center gap-1 text-[11px]",
        failed ? "text-block-text" : "text-muted-foreground",
        className,
      )}
    >
      <Zap className="size-3 shrink-0" aria-hidden />
      {handle ? <span className="shrink-0">{handle}</span> : null}
      <span className="truncate">{text}</span>
      {run.status === "fired" && run.replyStatus === "done" && run.replyUrl ? (
        <a
          href={run.replyUrl}
          target="_blank"
          rel="noopener noreferrer"
          onClick={(e) => e.stopPropagation()}
          className="shrink-0 underline underline-offset-2 hover:text-foreground"
        >
          {formatMessage({ id: "auto_plug.chip.reply_link", defaultMessage: "reply" })}
        </a>
      ) : null}
      {run.status === "fired" && run.repostStatus === "done" ? (
        <span className="shrink-0">· {formatMessage({ id: "auto_plug.chip.reposted", defaultMessage: "reposted" })}</span>
      ) : null}
    </span>
  )
}
