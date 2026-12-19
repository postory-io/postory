"use client";

import { useState } from "react";
import { useIntl } from "react-intl";
import Link from "next/link";
import { Loader2, Rss } from "lucide-react";

import { FeedEntries } from "@/components/feeds/FeedEntries";
import { FeedModeField } from "@/components/feeds/FeedModeField";
import { SalePauseLink, useSalePausedWhy } from "@/components/feeds/feedSalePause";
import { errorCodeLabel, manageAccountsLabel, modeLabel, pausedAccountsLabel, statusLabel, waitReasonLabel } from "@/components/feeds/feedText";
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
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import type { Feed, FeedMode } from "@/services/feeds";

const STATUS_VARIANT = { active: "run", off: "default", paused_credits: "wait", paused_plan: "wait", paused_failing: "block" } as const;

/**
 * One feed: its name and address, on / off / paused (and why), the accounts it
 * writes for, what each draft becomes, and Check now · Items · Turn off/on ·
 * Delete. Turning a paused feed on clears the pause.
 */
export function FeedCard({
  feed,
  accountNames,
  pausedAccountNames = [],
  slotsOff = false,
  maxFeeds,
  busy,
  version,
  onCheck,
  onToggle,
  onMode,
  onDelete,
}: {
  feed: Feed;
  /** The feed's accounts' labels; an account since disconnected is left out. */
  accountNames: string[];
  /** Its accounts over the plan's account limit (suspended): listed, with why and where to fix it. */
  pausedAccountNames?: string[];
  /** One of its channels has its posting slots off. */
  slotsOff?: boolean;
  /** How many feeds the plan runs. */
  maxFeeds: number;
  busy: boolean;
  version: number;
  onCheck: () => Promise<void>;
  onToggle: () => Promise<void>;
  onMode: (mode: FeedMode) => Promise<void>;
  onDelete: () => Promise<void>;
}) {
  const intl = useIntl();
  const pausedLabel = pausedAccountNames.length > 0 ? pausedAccountsLabel(intl, pausedAccountNames) : null;
  const [confirm, setConfirm] = useState(false);
  const [showItems, setShowItems] = useState(false);
  const [editMode, setEditMode] = useState(false);

  const error = feed.status !== "active" && feed.status !== "off" ? null : errorCodeLabel(intl, feed.last_error);
  const salePausedWhy = useSalePausedWhy(maxFeeds);
  const pausedWhy = {
    ...salePausedWhy,
    paused_failing: intl.formatMessage(
      {
        id: "feeds.paused.failing",
        defaultMessage: "Postory could not read this feed several times in a row ({reason}). Check the address, then turn it on.",
      },
      { reason: errorCodeLabel(intl, feed.last_error) ?? "—" }
    ),
  } as Record<string, string>;

  return (
    <Card data-testid="feed-card">
      <CardContent className="flex flex-col gap-3">
        <div className="flex flex-col gap-3">
          <div className="min-w-0">
            {/* The badge wraps under a long name on a narrow screen instead of cutting it. */}
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <div className="flex min-w-0 max-w-full items-center gap-2">
                <Rss className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                <span className="min-w-0 break-words text-sm font-medium" data-testid="feed-title">{feed.title ?? feed.url}</span>
              </div>
              <Badge variant={STATUS_VARIANT[feed.status]} size="sm" className="shrink-0" data-testid="feed-status">
                {statusLabel(intl, feed.status)}
              </Badge>
            </div>
            <p className="mt-1 break-all font-mono text-xs text-muted-foreground">{feed.url}</p>
            <p className="mt-1 break-words text-xs text-muted-foreground" data-testid="feed-accounts">
              {intl.formatMessage(
                { id: "feeds.for", defaultMessage: "For: {accounts}" },
                {
                  accounts: accountNames.length + pausedAccountNames.length
                    ? intl.formatList([...accountNames, ...pausedAccountNames], { type: "unit", style: "short" })
                    : "—",
                }
              )}
            </p>
            {pausedLabel && (
              <p className="mt-1 break-words text-xs text-wait-text" data-testid="feed-accounts-paused">
                {pausedLabel}{" "}
                <Link href="/settings/channels" className="underline underline-offset-2">
                  {manageAccountsLabel(intl)}
                </Link>
              </p>
            )}
            <p className="mt-1 text-xs text-muted-foreground" data-testid="feed-mode">{modeLabel(intl, feed.mode)}</p>
            <p className="mt-1 text-xs text-muted-foreground" data-testid="feed-counts">
              {intl.formatMessage(
                {
                  id: "feeds.counts",
                  defaultMessage: "{drafted, plural, one {# draft} other {# drafts}} · {waiting} waiting",
                },
                { drafted: feed.drafted_count, waiting: feed.waiting_count }
              )}
              {feed.last_polled_at && (
                <>
                  {" · "}
                  {intl.formatMessage({ id: "feeds.checked", defaultMessage: "checked" })}{" "}
                  {intl.formatDate(feed.last_polled_at, { dateStyle: "short", timeStyle: "short" })}
                </>
              )}
            </p>
            {(feed.wait_reason === "capped" || feed.wait_reason === "in_line") && (
              <p className="mt-1 text-xs text-muted-foreground" data-testid="feed-wait-why">
                {waitReasonLabel(intl, feed.wait_reason, feed.wait_until)}
              </p>
            )}
            {pausedWhy[feed.status] && (
              <p className="mt-1 text-xs text-block-text" data-testid="feed-paused-why">
                {pausedWhy[feed.status]}
                <SalePauseLink status={feed.status} />
              </p>
            )}
            {error && (
              <p className="mt-1 text-xs text-block-text" data-testid="feed-last-error">
                {intl.formatMessage({ id: "feeds.last_error", defaultMessage: "Last check failed: {reason}" }, { reason: error })}
              </p>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="outline" size="sm" disabled={busy} onClick={() => void onCheck()} data-testid="feed-check">
              {busy && <Loader2 className="mr-1.5 size-3.5 animate-spin" aria-hidden="true" />}
              {intl.formatMessage({ id: "feeds.check", defaultMessage: "Check now" })}
            </Button>
            <Button variant="outline" size="sm" aria-expanded={showItems} onClick={() => setShowItems((open) => !open)} data-testid="feed-items-toggle">
              {intl.formatMessage({ id: "feeds.items", defaultMessage: "Items" })}
            </Button>
            <Button variant="outline" size="sm" aria-expanded={editMode} onClick={() => setEditMode((open) => !open)} data-testid="feed-mode-toggle">
              {intl.formatMessage({ id: "feeds.change_mode", defaultMessage: "Change mode" })}
            </Button>
            <Button variant="outline" size="sm" disabled={busy} onClick={() => void onToggle()} data-testid="feed-toggle">
              {feed.is_active && !feed.paused_reason
                ? intl.formatMessage({ id: "feeds.turn_off", defaultMessage: "Turn off" })
                : intl.formatMessage({ id: "feeds.turn_on", defaultMessage: "Turn on" })}
            </Button>
            <Button variant="outline" size="sm" disabled={busy} onClick={() => setConfirm(true)} data-testid="feed-delete">
              {intl.formatMessage({ id: "feeds.delete", defaultMessage: "Delete" })}
            </Button>
          </div>
        </div>
        {editMode && (
          <FeedModeField
            value={feed.mode}
            disabled={busy}
            idPrefix={`feed-${feed.id}`}
            slotsOff={slotsOff}
            onChange={(mode) => void onMode(mode)}
          />
        )}
        {showItems && <FeedEntries feedId={feed.id} version={version} />}
      </CardContent>

      <AlertDialog open={confirm} onOpenChange={setConfirm}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {intl.formatMessage({ id: "feeds.delete_title", defaultMessage: "Delete {name}?" }, { name: feed.title ?? feed.url })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {intl.formatMessage({
                id: "feeds.delete_body",
                defaultMessage: "Postory stops reading this feed and forgets its items. Drafts it already made stay in Drafts.",
              })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{intl.formatMessage({ id: "feeds.cancel", defaultMessage: "Cancel" })}</AlertDialogCancel>
            <AlertDialogAction
              data-testid="feed-confirm-delete"
              onClick={() => {
                setConfirm(false);
                void onDelete();
              }}
            >
              {intl.formatMessage({ id: "feeds.delete", defaultMessage: "Delete" })}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </Card>
  );
}
