"use client";

import { useState } from "react";
import Link from "next/link";
import { useIntl } from "react-intl";
import { ExternalLink, Loader2 } from "lucide-react";

import { AiClientLogo } from "@/components/mcp/AiClientLogo";
import { McpPermissionRow } from "@/components/mcp/McpPermissionRow";
import { MCP_GUIDE_HREF } from "@/components/mcp/guide";
import { MCP_PERMISSIONS, permissionFor } from "@/components/mcp/permissions";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { TimeAgo } from "@/components/ui/time-ago";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { MCP_SCOPE_PUBLISH, type McpGrant } from "@/services/mcp";
import { Hint } from "@/components/ui/tooltip";

/**
 * One connected app: what it may do, when it last did something, and the way
 * out.
 *
 * The same four rows as the consent page (`components/mcp/permissions`). The
 * optional ones are the only controls. "Postory drafts" is never a checkbox the
 * user can change: the server refuses a PATCH that drops it, and a grant made
 * before it was always-on cannot gain it here — it shows unticked, with the
 * line that says to re-add Postory in the AI app
 * (`services/mcp_grants.grantable_scopes`).
 *
 * A row that needs another (`requires` in `permissions.ts`) cannot be switched
 * on while that one is off, and says why. Unticking the requirement unticks it:
 * the parent computes the next scope list with `nextGrantScopes`, so what the
 * PATCH sends is what the server would have stored anyway (`scopes.drop_unmet`).
 */
interface McpGrantCardProps {
  grant: McpGrant;
  /** Whether an optional scope is on; the parent owns the optimistic state. */
  onScopeChange: (scope: string, enabled: boolean) => Promise<void>;
  onDisconnect: () => Promise<void>;
  /**
   * Pause or resume THIS app alone. Runs through the parent's per-grant busy
   * scheme, the same as a scope change — a card has one request in flight, not
   * one per control.
   */
  onPauseChange: (paused: boolean) => Promise<void>;
  /** True while this card's own request is in flight. */
  busy: boolean;
  /** The account-wide "Pause AI access" is on: this app is refused too. */
  accessPaused?: boolean;
}

export function McpGrantCard({
  grant,
  onScopeChange,
  onDisconnect,
  onPauseChange,
  busy,
  accessPaused = false,
}: McpGrantCardProps) {
  const intl = useIntl();
  const [confirmOpen, setConfirmOpen] = useState(false);
  // Unticking Publish cancels this app's queued posts at once, and ticking it
  // again does not bring them back (`mcp_grants.update_grant_scopes`), so it
  // is confirmed — only when there is something to cancel.
  const [unpublishOpen, setUnpublishOpen] = useState(false);
  // What a publish drop or a disconnect would cancel now, counted with the
  // cancel's own filters (`publish/mcp_cancel.queued_counts`). A back
  // older than the field sends none: 0, no confirm.
  const queued = grant.queued_schedules ?? 0;
  const name = grant.client_name || intl.formatMessage({ id: "mcp.manage.unnamed_app", defaultMessage: "Unnamed AI agent" });
  // This app alone is stopped (`mcp_oauth_grants.paused_at`). Independent of
  // `status`: the backend keeps a paused grant `active` — it holds its scopes
  // and its tokens and needs no reconnecting — so every other predicate on this
  // card, the scope boxes included, behaves exactly as it does when running.
  const paused = grant.paused_at != null;
  // Optional in the generated contract (the field has a server default).
  const handles = grant.x_handles ?? [];
  // A permission the app never registered for cannot be granted from here at
  // all — "reconnect" is not a button Postory owns, it is something the user
  // does in the AI app. The row says how; the guide link says where.
  const hasUnrequested = MCP_PERMISSIONS.some(
    (row) => !row.locked && !grant.grantable_scopes.includes(row.scope)
  );

  return (
    <Card>
      {/* No extra top padding: `Card` already pads both ends (py-6), so a
          `pt-6` here doubled the top band against the bottom. */}
      {/* `@container`: what this header can afford is the CARD's width, not the
          viewport's — the expanded sidebar narrows the card by ~256 px, so a
          `sm:` switch put the name back on one row at iPad portrait while the
          card was still too narrow for it. Keyed to the
          viewport it would go wrong again the next time the shell changes. */}
      <CardContent className="@container flex flex-col gap-4">
        {/* Narrow card: the name block sits above the buttons. On one row a
            390 px card gave Pause and Disconnect their full width and left the
            app name about two characters.

            30rem is measured, not chosen: the row costs 24 px of logo, 20 px of
            gaps and 248 px of buttons, so at a 480 px content box the name has
            ~188 px — the width "Claude Code" needs. Below that the row cannot
            seat the name, so it stacks. */}
        <div className="flex flex-col gap-3 @[30rem]:flex-row @[30rem]:items-start @[30rem]:justify-between">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <AiClientLogo clientName={grant.client_name} size="card" />
              {/* `truncate` needs the span's own `min-w-0`: a flex item's
                  min-width is its content, so a long name overflowed the row
                  instead of eliding. */}
              <span className="min-w-0 truncate text-sm font-medium">{name}</span>
            </div>
            {(grant.status !== "active" || grant.credentials_status === "reconnect_required") && <p className="mt-1 text-xs text-block-text">{intl.formatMessage({ id: "mcp.manage.reconnect", defaultMessage: "Reconnect required. This agent no longer has access." })}</p>}
            {grant.status === "active" && grant.credentials_status === "awaiting_connection" && (
              <p className="mt-1 text-xs text-muted-foreground">{intl.formatMessage({ id: "mcp.manage.awaiting_connection", defaultMessage: "Finish connecting in your AI agent. If the connection request expires, start it again there." })}</p>
            )}
            {accessPaused && grant.status === "active" && (
              <p className="mt-1 text-xs font-medium text-spot-text" data-testid="mcp-grant-paused">
                {intl.formatMessage({ id: "mcp.manage.grant_paused", defaultMessage: "Access paused" })}
              </p>
            )}
            {paused && (
              <>
                <p className="mt-1 text-xs font-medium text-spot-text" data-testid="mcp-grant-app-paused">
                  {intl.formatMessage({ id: "mcp.manage.app_paused_badge", defaultMessage: "Paused" })}
                </p>
                {/* What a pause actually costs, said here rather than found out
                    as a delivery that never went (`mcp_grant_pause.py`). */}
                <p className="mt-1 text-xs text-muted-foreground" data-testid="mcp-grant-app-paused-hint">
                  {intl.formatMessage({
                    id: "mcp.manage.app_paused_hint",
                    defaultMessage: "This agent can’t read or do anything until you resume it. Posts it already scheduled are skipped while it is paused.",
                  })}
                </p>
              </>
            )}
            <p className="mt-1 text-xs text-muted-foreground">
              {intl.formatMessage({ id: "mcp.manage.grant_connected", defaultMessage: "Connected" })}{" "}
              <TimeAgo date={grant.created_at} />
              {" · "}
              {grant.last_used_at ? (
                <>
                  {intl.formatMessage({ id: "mcp.manage.group_last_used", defaultMessage: "last used" })}{" "}
                  <TimeAgo date={grant.last_used_at} />
                  {grant.last_used_tool ? ` (${grant.last_used_tool})` : ""}
                </>
              ) : (
                intl.formatMessage({ id: "mcp.manage.group_not_used", defaultMessage: "not used yet" })
              )}
            </p>
            {/* A grant reaches every account the user has (X, Threads, Bluesky, LinkedIn), not one of them. */}
            {handles.length > 0 && (
              <p className="mt-1 break-words text-xs text-muted-foreground" data-testid="mcp-grant-reach">
                {intl.formatMessage(
                  { id: "mcp.manage.reaches", defaultMessage: "Reaches: {accounts}" },
                  {
                    accounts: intl.formatList(
                      handles.map((handle) => `@${handle}`),
                      { type: "unit", style: "short" }
                    ),
                  }
                )}
              </p>
            )}
          </div>
          {/* Pause sits beside Disconnect because it is the same decision one
              notch softer: stop this app, keep it. While the account-wide
              pause is on it would change nothing the user can see — every app
              is already refused — so it is disabled and says why. */}
          <div className="flex shrink-0 flex-col items-start gap-1 @[30rem]:items-end">
            <div className="flex flex-wrap items-center gap-2">
              <Hint
                content={
                  accessPaused
                    ? intl.formatMessage({ id: "mcp.manage.app_pause_blocked", defaultMessage: "AI access is paused for all agents" })
                    : undefined
                }
              >
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => void onPauseChange(!paused)}
                  disabled={busy || accessPaused || grant.status !== "active"}
                  data-testid="mcp-grant-pause"
                >
                  {paused
                    ? intl.formatMessage({ id: "mcp.manage.resume_app", defaultMessage: "Resume" })
                    : intl.formatMessage({ id: "mcp.manage.pause_app", defaultMessage: "Pause this agent" })}
                </Button>
              </Hint>
              <Button
                variant="outline"
                size="sm"
                onClick={() => setConfirmOpen(true)}
                disabled={busy}
              >
                {intl.formatMessage({ id: "mcp.manage.disconnect", defaultMessage: "Disconnect" })}
              </Button>
            </div>
            {accessPaused && (
              <p className="text-left text-[11px] text-muted-foreground @[30rem]:text-right" data-testid="mcp-grant-pause-blocked">
                {intl.formatMessage({ id: "mcp.manage.app_pause_blocked", defaultMessage: "AI access is paused for all agents" })}
              </p>
            )}
          </div>
        </div>

        <div className="flex flex-col gap-3 border-t pt-4">
          {MCP_PERMISSIONS.map((row) => {
            const { scope, labelId, label, hintId, hint, locked, requires } = row;
            const held = grant.scopes.includes(scope);
            // A row that needs another one (`permissions.ts`, the FE half of
            // `scopes.PREREQUISITES`): while the requirement is off the row
            // cannot be turned ON — the server would drop it — but a row that
            // is already on stays switchable, because taking a permission away
            // must never be the thing this blocks.
            const requirementMissing =
              requires !== undefined && !grant.scopes.includes(requires);
            // The server says what this grant may be set to (the app's own DCR
            // registration, not the product's scope list). A box outside that
            // set could only ever fail, so it is shown disabled with the reason
            // instead of pretending to be a choice.
            const grantable = grant.grantable_scopes.includes(scope);
            // Whether the missing requirement is a box the user can tick RIGHT
            // HERE. It is, unless it is the always-on drafts row or a scope the
            // app never registered for — the two cases where the only way
            // through is re-adding Postory in the AI app.
            const requirementFixableHere =
              requires !== undefined &&
              permissionFor(requires)?.locked !== true &&
              grant.grantable_scopes.includes(requires) &&
              grant.status === "active";
            let note: string | undefined;
            if (locked && !held) {
              // Drafts is never a checkbox here (`grantable_scopes` drops it
              // unless already held), so the fix is re-adding the app, not a
              // "reconnect" Postory has no button for.
              note = intl.formatMessage({
                id: "mcp.scope.reconnect",
                defaultMessage: "This agent was connected without it. To turn it on, remove Postory in your AI agent and add it again.",
              });
            } else if (!locked && !grantable) {
              // The old line said "Reconnect the app" with nothing here that
              // could do it. The only way through is the AI app's own connector
              // settings.
              note = intl.formatMessage({
                id: "mcp.scope.not_requested",
                defaultMessage: "To add this permission, remove Postory in your AI agent and add it again.",
              });
            } else if (requirementMissing && row.requiresNoteId) {
              // Publishing acts on a draft and an import writes the archive it
              // reads, so the server refuses those tools — and drops the scope
              // — without the row they need. Said here rather than left as a
              // box that does nothing.
              //
              // Which sentence depends on whether the requirement is a box on
              // this card: "Read your channel data" usually is, so the note
              // points at it instead of sending the user off to re-add the app.
              // The English text rides on the row: the id is data, so there
              // is no literal here for `locales/callSites.test.ts` to check,
              // and a missing key would render the raw id.
              const useHere =
                requirementFixableHere && row.requiresConsentNoteId !== undefined;
              note = intl.formatMessage({
                id: useHere ? row.requiresConsentNoteId! : row.requiresNoteId,
                defaultMessage: useHere ? row.requiresConsentNote : row.requiresNote,
              });
            }
            return (
              <McpPermissionRow
                key={scope}
                label={intl.formatMessage({ id: labelId, defaultMessage: label })}
                hint={intl.formatMessage({ id: hintId, defaultMessage: hint })}
                note={note}
                checked={held}
                // The same always-on row as the consent page, so it carries the
                // same lock: the boxes left in clay are the ones this card can
                // actually change.
                locked={locked}
                disabled={
                  locked ||
                  busy ||
                  !grantable ||
                  grant.status !== "active" ||
                  (requirementMissing && !held)
                }
                testId={`mcp-scope-${scope}`}
                onCheckedChange={(checked) => {
                  if (scope === MCP_SCOPE_PUBLISH && !checked) {
                    setUnpublishOpen(true);
                    return;
                  }
                  void onScopeChange(scope, checked);
                }}
              />
            );
          })}
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
            <Button asChild variant="link" className="h-auto self-start p-0"><Link href={`/settings/ai-apps?tab=activity&app=${encodeURIComponent(grant.client_id)}`}>{intl.formatMessage({ id: "mcp.manage.view_activity", defaultMessage: "View activity" })}</Link></Button>
            {hasUnrequested && (
              <Button asChild variant="link" className="h-auto self-start p-0" data-testid="mcp-grant-guide">
                <Link href={MCP_GUIDE_HREF} target="_blank" rel="noopener noreferrer">
                  {intl.formatMessage({ id: "mcp.manage.guide", defaultMessage: "How to connect" })}
                  <ExternalLink className="ml-1.5 size-3.5" aria-hidden="true" />
                </Link>
              </Button>
            )}
          </div>
          {/* Both halves are the app's NEXT CALL. Every call intersects this
              grant with a ceiling taken from the app's DCR registration, not
              from the access token it is holding (`mcp/auth.py`), so a ticked
              box needs neither a reconnect nor a token refresh — it is not a
              24-hour wait any more.

              Only for a grant that can still call: the same predicate as the
              reconnect banner above, negated. A revoked grant or one whose
              credentials are gone makes no calls at all and every box here is
              disabled, so both halves of the sentence are false there — and the
              banner already says the one thing that helps (re-add the app), so
              nothing replaces it. A paused app keeps its tokens (pause is
              enforced per tool call, `mcp/auth.py`), and an
              `awaiting_connection` grant calls once the connect it is still
              waiting for finishes — the line holds for both. */}
          {grant.status === "active" &&
            grant.credentials_status !== "reconnect_required" && (
              <p className="text-xs text-muted-foreground" data-testid="mcp-grant-refresh-note">{intl.formatMessage({ id: "mcp.manage.refresh_note", defaultMessage: "Removing permission takes effect immediately. Removing Publish & schedule also cancels the posts this agent scheduled, stops the repeats and Auto-plugs it set and turns off its auto-scheduling RSS feeds. Adding one reaches the agent on its next call — no reconnect." })}</p>
            )}
          {busy && (
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <Loader2 className="size-3 animate-spin" />{" "}
              {intl.formatMessage({ id: "mcp.manage.saving", defaultMessage: "Saving…" })}
            </div>
          )}
          {/*
            Taking publishing away cancels what this app had already queued, and
            the server answers with how many. Said here rather than left for the
            user to discover as an emptier calendar. 0 on every other response,
            so the line only exists when something actually happened.
          */}
          {grant.cancelled_schedules > 0 && (
            <div className="text-xs text-muted-foreground">
              {intl.formatMessage(
                {
                  id: "mcp.manage.cancelled_schedules",
                  defaultMessage: "{count, plural, one {# queued post cancelled.} other {# queued posts cancelled.}}",
                },
                { count: grant.cancelled_schedules }
              )}
            </div>
          )}
        </div>
      </CardContent>

      <AlertDialog open={confirmOpen} onOpenChange={setConfirmOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {intl.formatMessage({ id: "mcp.manage.disconnect_title", defaultMessage: "Disconnect {name}?" }, { name })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {intl.formatMessage({
                id: "mcp.manage.disconnect_body",
                defaultMessage: "It loses access to your Postory account immediately. Posts it scheduled are cancelled, repeats, Auto-plugs and auto-scheduling RSS feeds it set stop, and webhooks it created are turned off with their pending deliveries dropped. Everything else it created stays. You can connect it again at any time.",
              })}
            </AlertDialogDescription>
            {queued > 0 && (
              <p className="text-sm font-medium" data-testid="mcp-disconnect-queued">
                {intl.formatMessage(
                  {
                    id: "mcp.manage.disconnect_queued",
                    defaultMessage: "{count, plural, one {# queued post from this agent will be cancelled.} other {# queued posts from this agent will be cancelled.}}",
                  },
                  { count: queued }
                )}
              </p>
            )}
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>
              {intl.formatMessage({ id: "mcp.manage.keep_connected", defaultMessage: "Keep connected" })}
            </AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                setConfirmOpen(false);
                void onDisconnect();
              }}
            >
              {intl.formatMessage({ id: "mcp.manage.disconnect", defaultMessage: "Disconnect" })}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={unpublishOpen} onOpenChange={setUnpublishOpen}>
        <AlertDialogContent data-testid="mcp-unpublish-confirm">
          <AlertDialogHeader>
            <AlertDialogTitle>
              {intl.formatMessage({ id: "mcp.manage.unpublish_title", defaultMessage: "Remove publishing from {name}?" }, { name })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {intl.formatMessage({
                id: "mcp.manage.unpublish_body",
                defaultMessage: "Removing this permission stops the repeats and Auto-plugs this agent set and turns off its auto-scheduling RSS feeds. Ticking the box again won’t bring them back.",
              })}
            </AlertDialogDescription>
            {queued > 0 && (
              <p className="text-sm font-medium" data-testid="mcp-unpublish-queued">
                {intl.formatMessage(
                  {
                    id: "mcp.manage.unpublish_queued",
                    defaultMessage: "{count, plural, one {# queued post from this agent will be cancelled.} other {# queued posts from this agent will be cancelled.}}",
                  },
                  { count: queued }
                )}
              </p>
            )}
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>
              {intl.formatMessage({ id: "mcp.manage.unpublish_keep", defaultMessage: "Keep publishing" })}
            </AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                setUnpublishOpen(false);
                void onScopeChange(MCP_SCOPE_PUBLISH, false);
              }}
            >
              {queued > 0
                ? intl.formatMessage({ id: "mcp.manage.unpublish_confirm", defaultMessage: "Remove and cancel posts" })
                : intl.formatMessage({ id: "mcp.manage.unpublish_remove", defaultMessage: "Remove publishing" })}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </Card>
  );
}
