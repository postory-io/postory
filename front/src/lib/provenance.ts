/**
 * Which writes an agent made — the front's twin of
 * `back/app/services/posts/provenance.py`. `created_via` `mcp` (an AI app) and `api`
 * (a `pst_` API key) get the source chip
 * (`ViaAiAppChip`, which words each one); every other value gets none.
 */
export const AGENT_SOURCES = ["mcp", "api"] as const

export function isAgentWrite(createdVia?: string | null): boolean {
  return createdVia != null && (AGENT_SOURCES as readonly string[]).includes(createdVia)
}
