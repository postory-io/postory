/**
 * `@slug` in a chat message: a connector the user named. The rule is
 * `components/chat/atTokens.ts` (the elements' too: one `@` namespace). The slug is the
 * server's stored `chat_slug`: a catalog connector's catalog slug (`notion`), a custom one's name as a slug.
 */
import { atQueryAt, atTokens } from "@/components/chat/atTokens"
import { addToken, cutTokens, type TextQuery } from "@/components/skills/textMenuQuery"
import type { ToolConnection } from "@/services/toolConnectors"

export interface ConnectorChoice {
  id: string
  slug: string
  connection: ToolConnection
}

/** Each connection with its `@slug`: the server's own (`chat_slug`, `tool_connectors.chat_slugs`), the one it reads back. */
export function connectorChoices(connections: ToolConnection[]): ConnectorChoice[] {
  return connections.map((connection) => ({ id: connection.id, slug: connection.chat_slug.toLowerCase(), connection }))
}

/** Each `@slug` in `text`: where its `@` is and its slug, lowercase. */
export const connectorTokens = atTokens

/** The connectors `text` names by `@slug`, in its order, each once (Elements' `typedElements`). */
export function typedConnectors(text: string, choices: ConnectorChoice[]): ConnectorChoice[] {
  const bySlug = new Map(choices.map((choice) => [choice.slug, choice]))
  const slugs = new Set(connectorTokens(text).map((token) => token.slug))
  return [...slugs].flatMap((slug) => bySlug.get(slug) ?? [])
}

/** `value` with `@slug ` added at its end (a Connectors tab row on). */
export function addConnectorSlug(value: string, slug: string): string {
  return addToken(value, `@${slug}`)
}

/** `value` with every `@slug` of this connector taken out (the row off). */
export function removeConnectorSlug(value: string, slug: string): string {
  return cutTokens(value, connectorTokens(value).filter((token) => token.slug === slug).map((token) => token.start), slug)
}

/** The `@query` ending at `caret`, or null (`me@` is no query). */
export function connectorQueryAt(value: string, caret: number): TextQuery | null {
  return atQueryAt(value, caret)
}

/** The connectors a query finds: their slug starts with it (first), or a word of their name does; `@` alone, all. */
export function matchConnectors(choices: ConnectorChoice[], query: string): ConnectorChoice[] {
  const q = query.toLocaleLowerCase()
  if (!q) return choices
  const bySlug = choices.filter((one) => one.slug.startsWith(q))
  const byName = choices.filter((one) => !bySlug.includes(one)
    && one.connection.name.toLocaleLowerCase().split(/[\s\-_.]+/).some((word) => word.startsWith(q)))
  return [...bySlug, ...byName]
}
