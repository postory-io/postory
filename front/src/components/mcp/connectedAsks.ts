import { MCP_SCOPE_DATA, type McpGrant } from "@/services/mcp";

/**
 * Whether `/settings/ai-apps` shows the "connected, never used" prompts card.
 *
 * The hosted edition sends a letter that lands here to the same people (its
 * `idle_grant`): change them together. As far as this page can see them:
 * - AI access is not paused account-wide;
 * - no connected app has ever been used (the letter also counts revoked grants
 *   and tool-call audit rows, which this page does not load);
 * - the user has an account Postory can post to (`x_handles`, the same list on
 *   every row: every publishing network's accounts). Token health is not on this
 *   page, so a connection that needs reconnecting still counts here while the
 *   letter skips it;
 * - some app can answer them now: not paused, live (`status`, which folds in a
 *   token_version bump), its client holds working credentials, and it was
 *   given account data (the replies and review asks read it, and so does
 *   the plan). One paused app beside an idle, active, data-scoped one
 *   still qualifies — as it does for the letter.
 */
export function showsConnectedAsks(
  grants: readonly McpGrant[],
  accessPaused: boolean
): boolean {
  if (accessPaused || grants.length === 0) return false;
  if (!grants.every((g) => g.last_used_at == null)) return false;
  if ((grants[0].x_handles?.length ?? 0) === 0) return false;
  return grants.some(
    (g) =>
      g.paused_at == null &&
      g.status === "active" &&
      g.credentials_status === "active" &&
      g.scopes.includes(MCP_SCOPE_DATA)
  );
}
