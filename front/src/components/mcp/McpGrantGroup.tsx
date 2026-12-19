"use client";

import { useState, type ReactNode } from "react";
import { useIntl } from "react-intl";
import { ChevronDown, Loader2 } from "lucide-react";

import { AiClientLogo } from "@/components/mcp/AiClientLogo";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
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
import { cn } from "@/lib/utils";
import type { McpGrant } from "@/services/mcp";

import type { AiAppGroup } from "./aiAppFamilies";

/**
 * One AI app on the Connected apps list: a single row with how many
 * connections it holds and when it last did something, opening onto its
 * connection cards. A one-connection app opens by default, so its controls
 * are not a click away; an app that piled up connections starts closed.
 *
 * Superseded connections idle for 30 days sit under "Older connections", with
 * one button that disconnects them all. The server decides which they are
 * and re-checks at the click (`services/mcp_grant_groups.py`), so a connection
 * used since this page loaded is never taken away.
 */
interface McpGrantGroupProps {
  group: AiAppGroup;
  renderCard: (grant: McpGrant) => ReactNode;
  onPruneOlder: () => Promise<void>;
  pruneBusy: boolean;
}

export function McpGrantGroup({ group, renderCard, onPruneOlder, pruneBusy }: McpGrantGroupProps) {
  const intl = useIntl();
  const total = group.current.length + group.older.length;
  const [open, setOpen] = useState(total === 1);
  const [olderOpen, setOlderOpen] = useState(false);
  const olderQueued = group.older.reduce((sum, grant) => sum + (grant.queued_schedules ?? 0), 0);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const { family } = group;
  const panelId = `mcp-group-${group.key.replace(/[^a-zA-Z0-9_-]/g, "-")}`;

  return (
    <section className="flex flex-col gap-3" data-testid="mcp-grant-group" data-group={group.key}>
      <Card className="py-0">
        <button
          type="button"
          aria-expanded={open}
          aria-controls={panelId}
          onClick={() => setOpen((value) => !value)}
          className="flex w-full min-w-0 items-center gap-3 rounded-2xl px-6 py-4 text-left outline-none focus-visible:ring-2 focus-visible:ring-spot-text"
        >
          <AiClientLogo brandKey={family.brandKey} size="md" />
          <span className="min-w-0 flex-1">
            <span className="block truncate text-sm font-medium">
              {family.label}
              {family.surfaces && (
                <span className="font-normal text-muted-foreground" data-testid="mcp-group-surfaces">
                  {" "}
                  {intl.formatMessage({ id: "mcp.manage.group_surfaces", defaultMessage: "(web, desktop, mobile)" })}
                </span>
              )}
            </span>
            <span className="block text-xs text-muted-foreground" data-testid="mcp-group-meta">
              {intl.formatMessage(
                { id: "mcp.manage.group_count", defaultMessage: "{count, plural, one {# connection} other {# connections}}" },
                { count: total }
              )}
              {" · "}
              {group.lastUsedAt ? (
                <>
                  {intl.formatMessage({ id: "mcp.manage.group_last_used", defaultMessage: "last used" })}{" "}
                  <TimeAgo date={group.lastUsedAt} />
                </>
              ) : (
                intl.formatMessage({ id: "mcp.manage.group_not_used", defaultMessage: "not used yet" })
              )}
            </span>
          </span>
          <ChevronDown
            aria-hidden="true"
            className={cn("size-4 shrink-0 text-muted-foreground transition-transform", open && "rotate-180")}
          />
        </button>
      </Card>

      {open && (
        <div id={panelId} className="flex flex-col gap-3 border-l-2 border-border pl-3 sm:pl-4">
          {group.current.map(renderCard)}
          {group.older.length > 0 && (
            <div className="flex flex-col gap-3" data-testid="mcp-group-older">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-auto px-0 text-muted-foreground"
                  aria-expanded={olderOpen}
                  onClick={() => setOlderOpen((value) => !value)}
                  data-testid="mcp-group-older-toggle"
                >
                  {intl.formatMessage(
                    { id: "mcp.manage.group_older", defaultMessage: "Older connections ({count})" },
                    { count: group.older.length }
                  )}
                  <ChevronDown aria-hidden="true" className={cn("ml-1 size-3.5 transition-transform", olderOpen && "rotate-180")} />
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={pruneBusy}
                  onClick={() => setConfirmOpen(true)}
                  data-testid="mcp-group-prune"
                >
                  {pruneBusy && <Loader2 className="mr-1.5 size-3.5 animate-spin" aria-hidden="true" />}
                  {intl.formatMessage({ id: "mcp.manage.group_prune", defaultMessage: "Disconnect older" })}
                </Button>
              </div>
              <p className="text-xs text-muted-foreground">
                {intl.formatMessage({
                  id: "mcp.manage.group_older_hint",
                  defaultMessage: "Replaced by a newer connection of this agent and not used for 30 days. They usually come from removing and re-adding Postory in the agent.",
                })}
              </p>
              {olderOpen && group.older.map(renderCard)}
            </div>
          )}
        </div>
      )}

      <AlertDialog open={confirmOpen} onOpenChange={setConfirmOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {intl.formatMessage(
                { id: "mcp.manage.group_prune_title", defaultMessage: "Disconnect {count, plural, one {# older {app} connection} other {# older {app} connections}}?" },
                { count: group.older.length, app: family.label }
              )}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {intl.formatMessage({
                id: "mcp.manage.group_prune_body",
                defaultMessage: "Connections used in the last 30 days stay connected. Posts these scheduled are cancelled, repeats, Auto-plugs and auto-scheduling RSS feeds they set stop, and webhooks they created are turned off with their pending deliveries dropped. Everything else they created stays.",
              })}
            </AlertDialogDescription>
            {/* A prune is a disconnect of each older row (`revoke_row`), so it
                cancels what they queued: the sum of their counts. A row used
                since the page loaded stays, so it is at most this. */}
            {olderQueued > 0 && (
              <p className="text-sm font-medium" data-testid="mcp-group-prune-queued">
                {intl.formatMessage(
                  {
                    id: "mcp.manage.group_prune_queued",
                    defaultMessage: "{count, plural, one {# queued post from these connections will be cancelled.} other {# queued posts from these connections will be cancelled.}}",
                  },
                  { count: olderQueued }
                )}
              </p>
            )}
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>
              {intl.formatMessage({ id: "mcp.manage.group_prune_keep", defaultMessage: "Keep them" })}
            </AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                setConfirmOpen(false);
                void onPruneOlder();
              }}
            >
              {intl.formatMessage({ id: "mcp.manage.group_prune", defaultMessage: "Disconnect older" })}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}
