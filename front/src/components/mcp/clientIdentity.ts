import type { IntlShape } from "react-intl"

import type { McpClientKind } from "@/types/mcpClient"

import { resolveAiClient, type ResolvedAiClient } from "./resolveAiClient"

export type { McpClientKind }

/**
 * Who is behind a grant, as the server sends it (`back/app/services/mcp_client_names.py`):
 * its kind and `label`, the name alone (the app's self-declared name, or the
 * key's own name). The server never bakes the "API key · " prefix into the
 * label, so it is worded here in the viewer's language.
 */

export interface McpClientIdentity {
  kind?: McpClientKind | null
  label?: string | null
}

/**
 * The kind a write's `created_via` alone proves, for a row whose grant is gone:
 * `api` (the REST API, keys only). `mcp` stays unknown — an API key
 * can call /mcp too.
 */
export function kindFromCreatedVia(createdVia?: string | null): McpClientKind | null {
  if (createdVia === "api") return "api_key"
  return null
}

/**
 * Logo and label for who is behind a row. An AI app goes through
 * `resolveAiClient` (its product name and logo; no name reads `fallbackLabel`);
 * a key reads "API key · n8n" on the MCP mark — never a brand
 * matched from the key's name, which the user typed.
 */
export function resolveClient(
  identity: McpClientIdentity,
  intl: IntlShape,
  fallbackLabel?: string,
): ResolvedAiClient {
  const name = (identity.label ?? "").trim()
  if (identity.kind === "api_key") {
    const label = name
      ? intl.formatMessage({ id: "mcp.client.api_key_named", defaultMessage: "API key · {name}" }, { name })
      : intl.formatMessage({ id: "mcp.client.api_key", defaultMessage: "API key" })
    return { brandKey: "mcp", label, known: false }
  }
  return resolveAiClient(identity.label, fallbackLabel)
}
