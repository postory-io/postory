/**
 * The URLs and the one date every other module on this page reads.
 *
 * Leaf module (it imports only the site's address) on purpose: `clients.chat.ts`, `clients.dev.ts`,
 * `content.ts`, `agentMarkdown.ts`, the page and the `agent.md` route all pull
 * these, and a primitive that several modules read has to live below all of
 * them (frontend standards, the re-export/TDZ note).
 */

import { SITE_URL } from "@/edition/site";

const PROD_ORIGIN = SITE_URL;

/** Hosted clients need an endpoint reachable from the vendor's servers. */
export const MCP_PUBLIC_SERVER_URL = `${PROD_ORIGIN}/mcp`;

export const CHATGPT_DIRECTORY_URL = "https://chatgpt.com/plugins/plugin_asdk_app_6b1d52001c9481918c121566c4d5c679";

/**
 * Postory's listing in Claude's connector directory (published 2026-12-05; the
 * portal's "View listing" link), in the form Anthropic documents for sharing
 * (claude.com/docs/connectors/building/directory-vs-custom). The slug is permanent.
 * A signed-out visitor is sent to sign in first.
 */
export const CLAUDE_DIRECTORY_URL = "https://claude.ai/directory/connectors/postory";

/**
 * Claude's "Add custom connector" dialog with Postory's server URL prefilled —
 * the fallback for an account that cannot see the directory listing
 * (claude.com/docs/connectors/building/directory-vs-custom). The link also
 * passes the name, but the dialog showed Claude's own suggestion,
 * so no copy promises it. The user reviews and confirms; the link grants nothing.
 */
export function claudeCustomConnectorLink(serverUrl: string, name = "Postory"): string {
  return `https://claude.ai/customize/connectors?modal=add-custom-connector&connectorName=${encodeURIComponent(name)}&connectorUrl=${encodeURIComponent(serverUrl)}`;
}

/**
 * `next dev` only. Next inlines `process.env.NODE_ENV` at build time, so a
 * production build (and a test run, `NODE_ENV=test`) takes the prod branch and
 * emits exactly the prod strings; `next dev` states the local stack so
 * we can connect a client to the local MCP server straight off the page.
 */
const IS_DEV = process.env.NODE_ENV === "development";

/** The local front, where `/ai-apps/connect` consent and `agent.md` are served. */
const DEV_FRONT_ORIGIN = "http://localhost:5550";

/**
 * The MCP endpoint a client connects to. The backend derives it as
 * `settings.mcp_public_origin + "/mcp"` — `back/app/config.py`'s
 * `mcp_public_origin` is this install's public address when `debug` is false,
 * so there the URL a client needs is exactly `<SITE_URL>/mcp`. Under
 * `next dev` it is the local backend, `http://localhost:5551/mcp`.
 *
 * `NEXT_PUBLIC_MCP_SERVER_URL` overrides both (e.g. an ngrok tunnel to the
 * local backend). It is inlined at build time and set nowhere today, so prod
 * is unaffected unless someone sets it for a prod build.
 */
export const MCP_SERVER_URL =
  process.env.NEXT_PUBLIC_MCP_SERVER_URL ||
  (IS_DEV ? "http://localhost:5551/mcp" : `${PROD_ORIGIN}/mcp`);

/**
 * Canonical page URL — what a user hands to an agent. Always prod, dev
 * included: it feeds the canonical/SEO metadata and the anchors in `agent.md`.
 */
export const MCP_PAGE_URL = `${PROD_ORIGIN}/features/mcp`;

/**
 * The machine-readable companion. Served by `agent.md/route.ts` from the same
 * data this page renders, so the two cannot drift. Follows the local front
 * under `next dev`, so the "give this link to your agent" prompt points an
 * agent at the local document — which itself states the local MCP_SERVER_URL.
 */
export const MCP_AGENT_DOC_PATH = "/features/mcp/agent.md";
export const MCP_AGENT_DOC_URL = `${IS_DEV ? DEV_FRONT_ORIGIN : PROD_ORIGIN}${MCP_AGENT_DOC_PATH}`;

/**
 * The day every per-client section was re-read against the vendor's own doc.
 * Rendered next to the sources, and carried into `agent.md`: these menus move,
 * and a reader deserves to know how old the instructions are.
 */
export const CLIENTS_CHECKED_ON = "2026-09-13";
