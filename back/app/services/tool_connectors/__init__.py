"""Tool connectors: the Postory Agent as an MCP client to a user's outside services.

``catalog`` (the 8 one-click servers) · ``outbound`` (the one pinned, bounded HTTP
layer every request to a user-named server goes through) · ``mcp_client``
(initialize, tools/list, tools/call over it) · ``discovery`` and ``oauth`` (the
connect) · ``snapshot`` (approved tools, hashes, policies) · ``credentials`` (the
one reader of a connection's secrets, back role only) · ``service`` (what the
routes call) · ``logs`` (events, call log, sweeps).
"""
