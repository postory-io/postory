import { GUIDES_URL } from "@/edition/site";

/** AI agents → Connect an agent: the app picker, each app's steps and the link
 *  to its guide above. Where an in-app "How to connect" goes. */
export const CONNECT_TAB_HREF = "/settings/ai-apps?tab=connect";

/** Whether the per-app setup guides are read on a public site (`GUIDES_URL`); else the Connect tab's steps are the guide. */
export const MCP_GUIDES: boolean = GUIDES_URL !== null;

/**
 * Where the workspace sends a user who wants the setup instructions.
 *
 * The per-app guides live on the public page and are maintained there
 * (`app/features/mcp`), so the workspace links out rather than keeping a second
 * copy to drift. Opened in a new tab everywhere: the sign-in the steps ask the
 * user to approve happens back in Postory. Without a public site, the Connect tab.
 *
 * Its own module on purpose — `McpPage` renders `McpSettings`, so a link both
 * of them read cannot live in either.
 */
export const MCP_GUIDE_HREF = GUIDES_URL === null ? CONNECT_TAB_HREF : `${GUIDES_URL}/features/mcp`;

/** A setup guide for one automation app (`brands.AUTOMATION_AGENTS`): its section of the guides, or its Connect steps. */
export function automationGuideHref(brand: string, anchor: string): string {
  return GUIDES_URL === null ? `${CONNECT_TAB_HREF}&client=${brand}` : `${GUIDES_URL}/features/mcp${anchor}`;
}
