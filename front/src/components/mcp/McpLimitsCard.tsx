"use client";

import { useIntl } from "react-intl";

import { Card, CardContent } from "@/components/ui/card";
import type { components } from "@/types/api.generated";

export type McpLimits = components["schemas"]["McpLimits"];

/**
 * The pacing the MCP server actually enforces, said on the page rather than
 * discovered as a refusal inside an AI app's chat.
 *
 * The numbers come from `GET /api/mcp/grants` (`McpLimits`, read from the live
 * settings at response time), never from a constant here — a deployment that
 * tunes `MCP_ACCOUNT_*` must not leave this card quoting the old figure.
 *
 * Two lanes, two sentences, guarded separately. Replies have their own budget
 * (`services/publish/reply_pacing.py`), counted apart from posts, and the
 * fields carrying it are as optional as every other field in the contract — a
 * browser talking to a server from before the reply lane shipped gets the post
 * sentence alone, not an empty card and not a sentence with a hole in it.
 *
 * Nothing at all is rendered when neither sentence has its numbers: one
 * sentence quoting a guessed figure would be worse than no sentence.
 */
export function McpLimitsCard({ limits }: { limits?: McpLimits }) {
  const intl = useIntl();
  const gap = limits?.gap_minutes;
  const cap = limits?.daily_cap;
  const bulk = limits?.bulk_max;
  const replyGap = limits?.reply_gap_minutes;
  const replyCap = limits?.reply_daily_cap;

  const showPosts =
    typeof gap === "number" &&
    typeof cap === "number" &&
    typeof bulk === "number";
  const showReplies =
    typeof replyGap === "number" && typeof replyCap === "number";

  if (!showPosts && !showReplies) {
    return null;
  }

  return (
    <Card data-testid="mcp-limits">
      <CardContent className="space-y-1 text-sm text-muted-foreground">
        {showPosts ? (
          <p>
            {intl.formatMessage(
              {
                id: "mcp.manage.limits",
                defaultMessage:
                  "Posts from AI agents: at least {gap} min apart · up to {cap} per channel per day · up to {bulk} in one batch.",
              },
              { gap, cap, bulk }
            )}
          </p>
        ) : null}
        {showReplies ? (
          <p>
            {intl.formatMessage(
              {
                id: "mcp.manage.limits_replies",
                defaultMessage:
                  "Replies from AI agents: at least {gap} min apart · up to {cap} per channel per day, counted separately from posts.",
              },
              { gap: replyGap, cap: replyCap }
            )}
          </p>
        ) : null}
      </CardContent>
    </Card>
  );
}
