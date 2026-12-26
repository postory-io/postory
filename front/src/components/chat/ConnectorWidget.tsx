"use client"

import { useEffect, useRef, useState } from "react"
import { useTheme } from "next-themes"
import { cn } from "@/lib/utils"
import type { ToolWidget } from "@/services/sessionToolSources"

type Message = { jsonrpc?: string; id?: number | string; method?: string; params?: Record<string, unknown> }
/** Its height until it says its own: a card that never does stays small. */
const FIRST_HEIGHT = 120
/** A card taller than this scrolls inside: one answer never takes the chat over. */
const MOST_HEIGHT = 1600

/**
 * The card a connector of ours draws of a call's answer, as Claude and ChatGPT draw it (MCP Apps,
 * `io.modelcontextprotocol/ui`): posts and profiles, a player, a video's words. Its document comes from our server with a
 * content policy of its own (`tool_connectors/widgets.py`) and runs in a frame allowed scripts alone, so it has no origin,
 * cookie or token of ours. It speaks JSON-RPC over postMessage; what it may ask: its height, a link opened, the whole window.
 * Nothing is drawn while it is read, nor once its answer is no longer kept.
 */
export function ConnectorWidget({ name, load }: { name: string; load: () => Promise<ToolWidget | null> }) {
  const { resolvedTheme } = useTheme()
  const theme = resolvedTheme === "dark" ? "dark" : "light"
  const frame = useRef<HTMLIFrameElement>(null)
  const loader = useRef(load)
  const [widget, setWidget] = useState<ToolWidget | null>(null)
  const [height, setHeight] = useState(FIRST_HEIGHT)
  const [full, setFull] = useState(false)
  const now = useRef({ theme, full, widget })
  useEffect(() => { now.current = { theme, full, widget } }, [theme, full, widget])

  useEffect(() => {
    let gone = false
    loader.current().then((got) => { if (!gone) setWidget(got) }, (error: unknown) => {
      console.error("[chat] connector card load failed", error) // reaches product analytics (ErrorReporter)
    })
    return () => { gone = true }
  }, [])

  useEffect(() => {
    const post = (message: Message & { result?: unknown; error?: unknown }) =>
      frame.current?.contentWindow?.postMessage({ jsonrpc: "2.0", ...message }, "*") // its origin is opaque: no other target names it
    const answer = (request: Message): unknown => {
      const params = request.params ?? {}
      switch (request.method) {
        case "ui/initialize":
          return {
            protocolVersion: "2026-01-26",
            hostInfo: { name: "postory", version: "1" },
            hostCapabilities: { openLinks: {} },
            hostContext: { theme: now.current.theme, displayMode: now.current.full ? "fullscreen" : "inline", availableDisplayModes: ["inline", "fullscreen"] },
          }
        case "ui/open-link":
          if (typeof params.url !== "string" || !/^https?:\/\//i.test(params.url)) return undefined
          window.open(params.url, "_blank", "noopener,noreferrer")
          return {}
        case "ui/request-display-mode":
          setFull(params.mode === "fullscreen")
          return { mode: params.mode === "fullscreen" ? "fullscreen" : "inline" }
        case "ping":
          return {}
        default:
          return undefined
      }
    }
    const onMessage = (event: MessageEvent) => {
      const message = event.data as Message | null
      if (!frame.current || event.source !== frame.current.contentWindow || message?.jsonrpc !== "2.0" || !message.method) return
      if (message.id !== undefined) {
        const result = answer(message)
        post(result === undefined ? { id: message.id, error: { code: -32601, message: "Method not found" } } : { id: message.id, result })
      } else if (message.method === "ui/notifications/initialized") {
        if (now.current.widget) post({ method: "ui/notifications/tool-result", params: { content: [], _meta: now.current.widget.data } })
      } else if (message.method === "ui/notifications/size-changed") {
        const asked = Number(message.params?.height)
        if (asked > 0 && !now.current.full) setHeight(Math.min(asked, MOST_HEIGHT))
      }
    }
    window.addEventListener("message", onMessage)
    return () => window.removeEventListener("message", onMessage)
  }, [])

  // The theme or its room changed: the card is told, never loaded anew, so a video goes on playing.
  useEffect(() => {
    frame.current?.contentWindow?.postMessage(
      { jsonrpc: "2.0", method: "ui/notifications/host-context-changed", params: { theme, displayMode: full ? "fullscreen" : "inline" } }, "*")
    if (!full) return
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") setFull(false) }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [theme, full])

  if (!widget) return null
  return (
    // The same element in both sizes: a frame moved in the page starts over.
    <div data-testid="connector-widget" className={cn(full ? "fixed inset-0 z-[100] bg-background" : "mt-1 w-full")}>
      <iframe
        ref={frame}
        title={name}
        srcDoc={widget.html}
        sandbox="allow-scripts"
        allow="fullscreen *; clipboard-write *"
        referrerPolicy="no-referrer"
        className="block w-full border-0 bg-transparent"
        // Its own colour scheme beside another's would paint the frame's ground white.
        style={{ height: full ? "100%" : height, colorScheme: theme }}
      />
    </div>
  )
}
