/**
 * Who is behind a grant, as the server sends it (`client_kind`,
 * `back/app/services/mcp_client_names.py`): an AI app over OAuth or a `pst_` API
 * key. Worded per locale by `components/mcp/clientIdentity`.
 */
export type McpClientKind = "ai_app" | "api_key"
