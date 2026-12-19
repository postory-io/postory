"use client"

import { useIntl, type IntlShape } from "react-intl"

import { AiClientLogo } from "@/components/mcp/AiClientLogo"
import type { BrandKey } from "@/components/mcp/aiClientBrands"
import { kindFromCreatedVia, resolveClient, type McpClientKind } from "@/components/mcp/clientIdentity"

/**
 * Provenance, not a status: this draft was written by a connected AI app over
 * MCP rather than in Postory — "via Claude Code" with that app's logo.
 *
 * `created_via` is a free string on the wire, so the chip renders for the one
 * value it has copy for and stays silent otherwise — a future provenance (a
 * different surface, a partner) must ship its own label rather than inherit
 * "via AI app" by accident. When the app is unknown (grant or client
 * registration gone, a row older than the grant link) it reads "via AI app" on
 * the generic MCP mark. The accent chip is the same one the approved-delivery
 * notice and calendar marker use, so those screens read as one feature.
 *
 * A post written with an API key is no AI app: `clientKind`
 * (`api_key`) words it "via API key · n8n" in the viewer's language,
 * on the MCP mark. `created_via` `api` (the REST API) renders
 * the same chip even when the grant is gone.
 */
/** The chip's words ("via AI app", "via API key"), or null for a provenance it has no copy for. */
export function viaAiAppText(
  intl: IntlShape,
  createdVia?: string | null,
  clientKind?: McpClientKind | null,
  clientLabel?: string | null,
): { text: string; brandKey: BrandKey } | null {
  const viaKey = kindFromCreatedVia(createdVia)
  if (createdVia !== "mcp" && viaKey === null) return null
  // An empty fallback, so "no usable name" is told apart from a real one and
  // the localized "via AI app" key is used for it.
  const client = resolveClient({ kind: clientKind ?? viaKey, label: clientLabel }, intl, "")
  const text = client.label
    ? intl.formatMessage(
        { id: "post_card.via_app", defaultMessage: "via {app}" },
        { app: client.label },
      )
    : intl.formatMessage({ id: "post_card.via_ai_app", defaultMessage: "via AI agent" })
  return { text, brandKey: client.brandKey }
}

export function ViaAiAppChip({
  createdVia,
  clientKind,
  clientLabel,
}: {
  createdVia?: string | null
  clientKind?: McpClientKind | null
  clientLabel?: string | null
}) {
  const intl = useIntl()
  const via = viaAiAppText(intl, createdVia, clientKind, clientLabel)
  if (via === null) return null
  return (
    <span
      data-testid="via-ai-app-chip"
      className="mr-1 inline-flex min-w-0 max-w-[12rem] items-center gap-1 bg-accent/10 px-2 py-0.5 text-[11px] text-spot-text"
    >
      <AiClientLogo brandKey={via.brandKey} size="xs" />
      <span className="truncate">{via.text}</span>
    </span>
  )
}
