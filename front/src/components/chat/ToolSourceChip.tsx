"use client"

import { useState } from "react"
import { useIntl } from "react-intl"
import { ExternalLink } from "lucide-react"
import type { ToolSource } from "@/services/sessionToolSources"
import { ToolCallBubble } from "./ToolCallBubble"
import { ToolSourceBody } from "./ToolSourceBody"

/** The most of a text the chat already holds that a chip shows (the server cuts a call's text the same). */
const STATIC_LIMIT_CHARS = 20 * 1024

/** A chip's content from the session itself (the older graph's read link or search: `parsed_content`,
 * `web_search_result`), cut as a call's view is. */
export function sessionSource(kind: "link" | "web_search", tool: string, text: string, sources: string[] = []): ToolSource {
  const shown = text.slice(0, STATIC_LIMIT_CHARS)
  return {
    kind, tool, text: shown, markdown: true, truncated: shown.length < text.length,
    shown_bytes: new TextEncoder().encode(shown).length, sources: sources.map((url) => ({ url })),
  }
}

export interface ToolSourceChipProps {
  toolName: string
  modelNames: Record<string, string>
  isActive?: boolean
  failed?: boolean
  /** Reads the call's content on the first open (the chat's owner: `getToolSource`). */
  load?: () => Promise<ToolSource>
  /** Content the chat already holds; with neither, the chip is a plain step. */
  source?: ToolSource
  /** A custom connector call's saved connection name. */
  connectorName?: string
}

/**
 * A tool chip that opens to what its call brought into the turn — a web search's results, a read link's
 * page, a connector's answer or write — as the agent read it. Closed by default; read once, on the first
 * open. Pulled text is the open web's or a user's tool's: markdown goes through the agent answer's
 * component map (`ToolSourceBody`), never raw HTML.
 */
export function ToolSourceChip({ toolName, modelNames, isActive, failed, load, source, connectorName }: ToolSourceChipProps) {
  const intl = useIntl()
  const [open, setOpen] = useState(false)
  const [view, setView] = useState<ToolSource | null>(source ?? null)
  const [state, setState] = useState<"idle" | "loading" | "failed">("idle")

  const read = () => {
    if (!load) return
    setState("loading")
    load().then((got) => { setView(got); setState("idle") }, (error: unknown) => {
      setState("failed")
      console.error("[chat] tool source load failed", error) // reaches product analytics (ErrorReporter)
    })
  }
  const toggle = () => {
    if (!open && !view && state !== "loading") read()
    setOpen(!open)
  }
  const openable = !isActive && (!!load || !!source)
  if (!openable) return <ToolCallBubble toolName={toolName} modelNames={modelNames} isActive={isActive} failed={failed} connectorName={connectorName} />

  return (
    <div className="flex w-full flex-col items-start">
      <ToolCallBubble
        toolName={toolName}
        modelNames={modelNames}
        failed={failed}
        connectorName={connectorName}
        onToggle={toggle}
        expanded={open}
        toggleLabel={open
          ? intl.formatMessage({ id: "chat.tool_source.hide", defaultMessage: "Hide what the agent read" })
          : intl.formatMessage({ id: "chat.tool_source.show", defaultMessage: "Show what the agent read" })}
      />
      {open && (
        <div className="mb-1 w-full max-w-[88%] min-w-0 max-h-96 overflow-y-auto rounded-xl border border-border/50 bg-background-secondary/50 px-3 py-2 text-xs text-muted-foreground">
          {state === "loading" && <p className="shimmer-text">{intl.formatMessage({ id: "chat.tool_source.loading", defaultMessage: "Loading..." })}</p>}
          {state === "failed" && (
            <p className="text-block-text">
              {intl.formatMessage({ id: "chat.tool_source.failed", defaultMessage: "Couldn't load this." })}{" "}
              <button type="button" onClick={read} className="tap-target cursor-pointer underline underline-offset-2">
                {intl.formatMessage({ id: "chat.tool_source.retry", defaultMessage: "Try again" })}
              </button>
            </p>
          )}
          {view && state !== "loading" && (
            <>
              {view.url && (
                <a href={view.url} target="_blank" rel="noopener noreferrer nofollow" className="mb-1.5 flex min-w-0 items-center gap-1 text-spot-text hover:underline">
                  <ExternalLink aria-hidden className="size-3 shrink-0" />
                  <span className="truncate">{view.url}</span>
                </a>
              )}
              <ToolSourceBody source={view} />
            </>
          )}
        </div>
      )}
    </div>
  )
}
