"use client"

import { useIntl } from "react-intl"

import { cn } from "@/lib/utils"

import type { TextPart } from "./textChange"

/** How a review marks a part that differs: taken out of the approved version, or new in the server's. */
export type ChangeMark = "removed" | "added"

export const CHANGE_MARK: Record<ChangeMark, string> = {
  removed: "rounded-sm bg-block/10 text-block-text line-through decoration-block-text/60",
  added: "rounded-sm bg-run/15 text-ink",
}

/**
 * A tool's input schema or annotations as the server sent them (JSON text, sorted and indented).
 * In a review, `lines` holds the changed lines and their context, each marked with − or + (not colour alone).
 * Cut at 8 KB, it says so: the text is then not whole JSON.
 */
export function ToolJsonText({ text, truncated, lines, mark, className, testId }: {
  text: string
  truncated: boolean
  lines?: TextPart[]
  mark?: ChangeMark
  className?: string
  testId?: string
}) {
  const intl = useIntl()
  return (
    <div className={cn("min-w-0", className)} data-testid={testId}>
      <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-muted/40 px-3 py-2 font-mono text-xs leading-relaxed text-ink">
        {lines && mark
          ? lines.map((line, i) => (
            <span key={i} className={cn("block", line.changed && CHANGE_MARK[mark], line.gap && "text-faint")} data-changed={line.changed || undefined}>
              {line.changed ? (mark === "added" ? "+ " : "− ") : "  "}{line.text}
            </span>
          ))
          : text.trim() || "{}"}
      </pre>
      {truncated && (
        <p className="mt-1 text-xs text-faint">
          {intl.formatMessage({ id: "tool_connectors.json_truncated", defaultMessage: "Cut at 8 KB." })}
        </p>
      )}
    </div>
  )
}
