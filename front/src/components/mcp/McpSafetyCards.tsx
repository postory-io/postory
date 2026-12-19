"use client";

import { useIntl } from "react-intl";

import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Switch } from "@/components/ui/switch";

/**
 * The two account-wide safety switches on MCP → Connected apps: how publishing
 * is approved, and the pause that stops every app at once.
 *
 * Split out of `McpSettings` as a pure move — it owns no state and no request.
 * Both switches are optimistic in the parent and roll back there on failure;
 * this file is the markup and nothing else, so a permission control has exactly
 * one place where its value is decided.
 *
 * Messages are looked up with a bare `intl.formatMessage({ id })`, like the rest
 * of this folder. Keep it that way, and keep the word the locale scanner looks
 * for out of this file entirely — comments included: `locales/callSites.test.ts`
 * decides per FILE, by a plain text search, so one mention anywhere in it pulls
 * every id here into all three catalogue assertions at once (measured: the
 * eight ids below failed on a doc comment that merely named the marker).
 */
export interface McpSafetyCardsProps {
  /** Whether a publish through an AI app has to be confirmed in the browser. */
  browserApproval: boolean;
  approvalBusy: boolean;
  onBrowserApprovalChange: (required: boolean) => void;
  /** The account-wide pause: every connected app refused while it is on. */
  accessPaused: boolean;
  pauseBusy: boolean;
  onPauseChange: (paused: boolean) => void;
  /**
   * Whether any app is connected. With none, the pause card has nothing to
   * pause — unless it is already ON, when hiding it would strand the user.
   */
  hasGrants: boolean;
}

export function McpSafetyCards({
  browserApproval,
  approvalBusy,
  onBrowserApprovalChange,
  accessPaused,
  pauseBusy,
  onPauseChange,
  hasGrants,
}: McpSafetyCardsProps) {
  const intl = useIntl();

  return (
    <>
      {/* Shown with no app connected too: how publishing is approved is worth
          choosing before the first app arrives, not after its first post. */}
      <Card>
        <CardHeader>
          <CardTitle className="text-base">
            {intl.formatMessage({ id: "mcp.manage.browser_approval" })}
          </CardTitle>
          <CardDescription>
            {intl.formatMessage({ id: "mcp.manage.browser_approval_hint" })}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="flex items-center justify-between gap-4">
            <div className="text-sm text-muted-foreground">
              {intl.formatMessage({
                id: browserApproval
                  ? "mcp.manage.browser_approval_on"
                  : "mcp.manage.browser_approval_off",
              })}
            </div>
            <Switch
              checked={browserApproval}
              disabled={approvalBusy}
              onCheckedChange={onBrowserApprovalChange}
              aria-label={intl.formatMessage({ id: "mcp.manage.browser_approval" })}
              data-testid="mcp-browser-approval"
            />
          </div>
        </CardContent>
      </Card>

      {/* Nothing to pause with no app connected — but a pause that is already
          ON stays visible, or it would be stuck: the column survives
          disconnecting every app, and the next app connected would find every
          call refused with no control on screen to explain it.
          The scheduled-posts sentence is what the publisher does: an AI-queued
          delivery whose time comes while paused is skipped for good (not
          retried, not restored on resume) and the user is notified
          (`tasks/publisher/scheduled.py`). */}
      {(hasGrants || accessPaused) && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">
              {intl.formatMessage({ id: "mcp.manage.pause_access" })}
            </CardTitle>
            <CardDescription>
              {intl.formatMessage({ id: "mcp.manage.pause_access_hint" })}
            </CardDescription>
          </CardHeader>
          <CardContent>
            <div className="flex items-center justify-between gap-4">
              <div className="text-sm text-muted-foreground">
                {intl.formatMessage({
                  id: accessPaused
                    ? "mcp.manage.pause_access_on"
                    : "mcp.manage.pause_access_off",
                })}
              </div>
              <Switch
                checked={accessPaused}
                disabled={pauseBusy}
                onCheckedChange={onPauseChange}
                aria-label={intl.formatMessage({ id: "mcp.manage.pause_access" })}
                data-testid="mcp-access-paused"
              />
            </div>
          </CardContent>
        </Card>
      )}
    </>
  );
}
