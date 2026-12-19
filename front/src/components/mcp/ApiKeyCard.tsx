"use client";

import { useState } from "react";
import { useIntl } from "react-intl";
import { KeyRound } from "lucide-react";

import { ApiKeyPermissionRows } from "@/components/mcp/ApiKeyPermissionRows";
import { OwnCopyLine } from "@/components/mcp/ownCopy";
import { MCP_PERMISSIONS } from "@/components/mcp/permissions";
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
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import type { ApiKey } from "@/services/apiKeys";

type Confirm = "rotate" | "revoke" | null;

/**
 * One API key: its name, the visible part of the key, what it may do (editable,
 * the key itself stays), when it was last used, and Rotate / Revoke — each behind
 * a confirm, because both break whatever is using the key (rotate after 24 hours). A key a sign-out
 * everywhere stopped offers Revoke alone.
 */
export function ApiKeyCard({
  apiKey,
  busy,
  onRotate,
  onRevoke,
  onSaveScopes,
}: {
  apiKey: ApiKey;
  busy: boolean;
  onRotate: () => Promise<void>;
  onRevoke: () => Promise<void>;
  /** Resolves true once saved: the dialog stays open on a failure. */
  onSaveScopes: (scopes: string[]) => Promise<boolean>;
}) {
  const intl = useIntl();
  const [confirm, setConfirm] = useState<Confirm>(null);
  // The optional rows ticked in "Edit permissions"; null while the dialog is closed.
  const [editing, setEditing] = useState<string[] | null>(null);
  // A key one's own copy of Postory works with: what it opens is fixed.
  const ownCopy = apiKey.kind === "copy_key";
  const optional = () => MCP_PERMISSIONS.filter((row) => !row.locked && apiKey.scopes.includes(row.scope)).map((row) => row.scope);
  const permissions = MCP_PERMISSIONS.filter((row) => apiKey.scopes.includes(row.scope)).map((row) =>
    intl.formatMessage({ id: row.labelId, defaultMessage: row.label })
  );

  return (
    <Card data-testid="api-key-card">
      <CardContent className="@container flex flex-col gap-3">
        <div className="flex flex-col gap-3 @[30rem]:flex-row @[30rem]:items-start @[30rem]:justify-between">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <KeyRound className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
              <span className="min-w-0 truncate text-sm font-medium">{apiKey.name}</span>
            </div>
            <p className="mt-1 truncate font-mono text-xs text-muted-foreground" data-testid="api-key-display">
              {apiKey.display}
            </p>
            {apiKey.status !== "active" && (
              <p className="mt-1 text-xs text-block-text">
                {intl.formatMessage({
                  id: "mcp.keys.stopped",
                  defaultMessage: "This key stopped working when you signed out everywhere or changed your password. Create a new one.",
                })}
              </p>
            )}
            {apiKey.previous_valid_until && (
              <p className="mt-1 text-xs text-muted-foreground" data-testid="api-key-overlap">
                {intl.formatMessage({ id: "mcp.keys.overlap", defaultMessage: "The previous key works until" })}{" "}
                {intl.formatDate(apiKey.previous_valid_until, { dateStyle: "medium", timeStyle: "short" })}
              </p>
            )}
            <p className="mt-1 text-xs text-muted-foreground">
              {intl.formatMessage({ id: "mcp.keys.created", defaultMessage: "Created" })}{" "}
              <TimeAgo date={apiKey.created_at} />
              {" · "}
              {apiKey.last_used_at ? (
                <>
                  {intl.formatMessage({ id: "mcp.keys.last_used", defaultMessage: "last used" })}{" "}
                  <TimeAgo date={apiKey.last_used_at} />
                  {apiKey.last_used_tool ? ` (${apiKey.last_used_tool})` : ""}
                </>
              ) : (
                intl.formatMessage({ id: "mcp.keys.not_used", defaultMessage: "not used yet" })
              )}
            </p>
            {ownCopy && <OwnCopyLine copy={apiKey.copy_link} />}
            {!ownCopy && permissions.length > 0 && (
              <p className="mt-1 break-words text-xs text-muted-foreground" data-testid="api-key-scopes">
                {intl.formatMessage(
                  { id: "mcp.keys.can", defaultMessage: "Can: {permissions}" },
                  { permissions: intl.formatList(permissions, { type: "unit", style: "short" }) }
                )}
              </p>
            )}
          </div>
          <div className="flex shrink-0 flex-wrap items-center gap-2">
            {/* A stopped key gets no Rotate: a new secret on its grant could never work (`rotate_key` refuses it). */}
            {apiKey.status === "active" && !ownCopy && (
              <Button variant="outline" size="sm" disabled={busy} onClick={() => setEditing(optional())} data-testid="api-key-edit">
                {intl.formatMessage({ id: "mcp.keys.edit", defaultMessage: "Edit permissions" })}
              </Button>
            )}
            {apiKey.status === "active" && (
              <Button variant="outline" size="sm" disabled={busy} onClick={() => setConfirm("rotate")} data-testid="api-key-rotate">
                {intl.formatMessage({ id: "mcp.keys.rotate", defaultMessage: "Rotate" })}
              </Button>
            )}
            <Button variant="outline" size="sm" disabled={busy} onClick={() => setConfirm("revoke")} data-testid="api-key-revoke">
              {intl.formatMessage({ id: "mcp.keys.revoke", defaultMessage: "Revoke" })}
            </Button>
          </div>
        </div>
      </CardContent>

      <Dialog open={editing !== null} onOpenChange={(open) => !open && setEditing(null)}>
        <DialogContent className="max-h-[85dvh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>
              {intl.formatMessage({ id: "mcp.keys.edit_title", defaultMessage: "What {name} can do" }, { name: apiKey.name })}
            </DialogTitle>
            <DialogDescription>
              {intl.formatMessage({
                id: "mcp.keys.edit_body",
                defaultMessage: "The key stays the same; the change applies to its next request. Turning off publishing cancels the posts it scheduled.",
              })}
            </DialogDescription>
          </DialogHeader>
          <div className="flex flex-col gap-3">
            <ApiKeyPermissionRows scopes={editing ?? []} disabled={busy} testIdPrefix="api-key-edit-scope" onChange={setEditing} />
          </div>
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setEditing(null)}>
              {intl.formatMessage({ id: "mcp.keys.cancel", defaultMessage: "Cancel" })}
            </Button>
            <Button
              variant="accent"
              size="sm"
              disabled={busy}
              data-testid="api-key-edit-save"
              onClick={() => void onSaveScopes(editing ?? []).then((saved) => saved && setEditing(null))}
            >
              {intl.formatMessage({ id: "mcp.keys.edit_save", defaultMessage: "Save" })}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <AlertDialog open={confirm !== null} onOpenChange={(open) => !open && setConfirm(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {confirm === "rotate"
                ? intl.formatMessage({ id: "mcp.keys.rotate_title", defaultMessage: "Rotate {name}?" }, { name: apiKey.name })
                : intl.formatMessage({ id: "mcp.keys.revoke_title", defaultMessage: "Revoke {name}?" }, { name: apiKey.name })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {confirm === "rotate"
                ? intl.formatMessage({
                    id: "mcp.keys.rotate_body",
                    defaultMessage: "You get a new key, shown once. The current key keeps working for 24 hours, so you have time to switch.",
                  })
                : intl.formatMessage({
                    id: "mcp.keys.revoke_body",
                    defaultMessage: "It stops working immediately. Posts it scheduled are cancelled, repeats, Auto-plugs and auto-scheduling RSS feeds it set stop, and webhooks it created are turned off with their pending deliveries dropped. Everything else it created stays.",
                  })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{intl.formatMessage({ id: "mcp.keys.cancel", defaultMessage: "Cancel" })}</AlertDialogCancel>
            <AlertDialogAction
              data-testid="api-key-confirm"
              onClick={() => {
                const action = confirm;
                setConfirm(null);
                void (action === "rotate" ? onRotate() : onRevoke());
              }}
            >
              {confirm === "rotate"
                ? intl.formatMessage({ id: "mcp.keys.rotate", defaultMessage: "Rotate" })
                : intl.formatMessage({ id: "mcp.keys.revoke", defaultMessage: "Revoke" })}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </Card>
  );
}
