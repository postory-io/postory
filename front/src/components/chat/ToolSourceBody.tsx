"use client"

import Markdown from "react-markdown"
import { useIntl } from "react-intl"
import type { ToolSource } from "@/services/sessionToolSources"
import { AGENT_MARKDOWN_COMPONENTS, REMARK_PLUGINS } from "./MarkdownMedia"
import { chatUrlTransform } from "./mediaRefResolver"

const PROSE = "prose prose-xs dark:prose-invert max-w-none text-xs text-muted-foreground leading-relaxed [overflow-wrap:anywhere] [&_pre]:overflow-x-auto [&_pre]:max-w-full [&_table]:block [&_table]:overflow-x-auto"
const PLAIN = "whitespace-pre-wrap [overflow-wrap:anywhere] font-sans text-xs leading-relaxed"

/** A search summary's `[n]` turned into a link to its n-th source. */
export function linkifyReferences(text: string, sources: string[]): string {
  if (sources.length === 0) return text
  return text.replace(/\[(\d+)\]/g, (match, num) => {
    const idx = parseInt(num, 10) - 1
    return idx >= 0 && idx < sources.length ? `[\\[${num}\\]](${sources[idx]})` : match
  })
}

/** A JSON answer (most connectors') as fields, each string as wrapped text: a page's text reads as text. */
function JsonValue({ value, depth = 0 }: { value: unknown; depth?: number }) {
  if (value === null || typeof value !== "object") {
    return <span className={PLAIN}>{typeof value === "string" ? value : JSON.stringify(value)}</span>
  }
  const entries = Array.isArray(value) ? value.map((v, i) => [String(i + 1), v] as const) : Object.entries(value)
  if (depth >= 4 || entries.length === 0) return <span className={PLAIN}>{JSON.stringify(value)}</span>
  return (
    <div className="flex flex-col gap-1">
      {entries.map(([key, v]) => (
        <div key={key} className={depth ? "border-l border-border/50 pl-2" : undefined}>
          <span className="text-faint">{key}</span>{" "}
          {v !== null && typeof v === "object" ? <JsonValue value={v} depth={depth + 1} /> : <JsonValue value={v} />}
        </div>
      ))}
    </div>
  )
}

function parsedJson(text: string): unknown {
  const start = text.trimStart()[0]
  if (start !== "{" && start !== "[") return undefined
  try { return JSON.parse(text) } catch { return undefined }
}

/** What one tool call brought in: a connector write's arguments and state, the text, its cut, a search's sources. */
export function ToolSourceBody({ source }: { source: ToolSource }) {
  const intl = useIntl()
  const sources = (source.sources ?? []).map((s) => s.url)
  const status = source.status && source.status !== "ok" ? {
    error: intl.formatMessage({ id: "chat.tool_source.status.error", defaultMessage: "The tool answered with an error" }),
    needs_approval: intl.formatMessage({ id: "chat.tool_source.status.needs_approval", defaultMessage: "Waiting for your approval" }),
    running: intl.formatMessage({ id: "chat.tool_source.status.running", defaultMessage: "Running" }),
    done: intl.formatMessage({ id: "chat.tool_source.status.done", defaultMessage: "Done" }),
    denied: intl.formatMessage({ id: "chat.tool_source.status.denied", defaultMessage: "Denied: nothing ran" }),
    expired: intl.formatMessage({ id: "chat.tool_source.status.expired", defaultMessage: "Expired: nothing ran" }),
    unavailable: intl.formatMessage({ id: "chat.tool_source.status.unavailable", defaultMessage: "No longer available" }),
  }[source.status] : null
  const json = source.markdown ? undefined : parsedJson(source.text)
  return (
    <div className="flex min-w-0 flex-col gap-2">
      {source.kind === "web_search" && source.title && <p className="text-faint">“{source.title}”</p>}
      {status && <p className="font-medium text-dim">{status}</p>}
      {source.args && (
        <div>
          <p className="text-faint">{intl.formatMessage({ id: "chat.tool_source.sent", defaultMessage: "Sent" })}</p>
          <pre className={PLAIN}>{source.args}</pre>
        </div>
      )}
      {source.text ? (
        source.markdown ? (
          <div className={PROSE}>
            <Markdown remarkPlugins={REMARK_PLUGINS} components={AGENT_MARKDOWN_COMPONENTS} urlTransform={chatUrlTransform}>
              {source.kind === "web_search" ? linkifyReferences(source.text, sources) : source.text}
            </Markdown>
          </div>
        ) : json !== undefined ? <JsonValue value={json} /> : <pre className={PLAIN}>{source.text}</pre>
      ) : !source.args && (
        <p>{intl.formatMessage({ id: "chat.tool_source.empty", defaultMessage: "Nothing came back." })}</p>
      )}
      {source.truncated && (
        <p className="text-faint">
          {intl.formatMessage({ id: "chat.tool_source.truncated", defaultMessage: "Showing the first {size} KB" },
            { size: Math.max(1, Math.round(source.shown_bytes / 1024)) })}
        </p>
      )}
      {sources.length > 0 && (
        <div className="border-t border-border/50 pt-1.5">
          <p className="mb-1 font-semibold text-faint">{intl.formatMessage({ id: "chat.tool_source.sources", defaultMessage: "Sources" })}</p>
          <ol className="space-y-1">
            {(source.sources ?? []).map((s, i) => (
              <li key={s.url + i} className="flex min-w-0 gap-1.5">
                <span className="shrink-0 text-faint">[{i + 1}]</span>
                <a href={s.url} target="_blank" rel="noopener noreferrer nofollow" className="truncate text-spot-text hover:underline">
                  {s.title || s.url}
                </a>
              </li>
            ))}
          </ol>
        </div>
      )}
    </div>
  )
}
