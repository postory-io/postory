"use client";

import { useEffect, useState } from "react";
import { useIntl } from "react-intl";
import Link from "next/link";
import { Loader2, RefreshCw } from "lucide-react";

import { entryErrorLabel, entryStatusLabel, waitReasonLabel } from "@/components/feeds/feedText";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { TimeAgo } from "@/components/ui/time-ago";
import { postsListPostUrl } from "@/lib/postsListUrl";
import { listFeedEntries, type FeedEntry } from "@/services/feeds";

const STATUS_VARIANT = { drafted: "run", new: "wait", drafting: "wait", failed: "block", skipped: "default" } as const;

/**
 * A feed's newest items and what became of each: a draft (linked to it in
 * Drafts, and its Studio chat), waiting (why: the feed off, out of credits,
 * the hourly cap, in line), skipped (why), or no draft (why).
 * `version` changes after Check now, so new rows show without a click.
 */
export function FeedEntries({ feedId, version }: { feedId: string; version: number }) {
  const intl = useIntl();
  const [rows, setRows] = useState<FeedEntry[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let active = true;
    listFeedEntries(feedId)
      .then((answer) => {
        if (!active) return;
        setRows(answer.entries);
        setFailed(false);
      })
      .catch((error) => {
        console.error("Could not load feed items", error);
        if (active) setFailed(true);
      });
    return () => {
      active = false;
    };
  }, [feedId, version, reload]);

  return (
    <div className="flex flex-col gap-2 border-t pt-3" data-testid="feed-entries">
      <div className="flex items-center justify-between gap-2">
        <h4 className="text-sm font-medium">{intl.formatMessage({ id: "feeds.entries", defaultMessage: "Recent items" })}</h4>
        <Button variant="ghost" size="sm" onClick={() => setReload((n) => n + 1)} data-testid="feed-entries-refresh">
          <RefreshCw className="mr-1.5 size-3.5" aria-hidden="true" />
          {intl.formatMessage({ id: "feeds.refresh", defaultMessage: "Refresh" })}
        </Button>
      </div>
      {failed ? (
        <p role="alert" className="text-xs text-block-text">
          {intl.formatMessage({ id: "feeds.entries_error", defaultMessage: "Could not load the items." })}
        </p>
      ) : rows === null ? (
        <Loader2 className="size-4 animate-spin text-muted-foreground" aria-hidden="true" />
      ) : rows.length === 0 ? (
        <p className="text-xs text-muted-foreground" data-testid="feed-entries-empty">
          {intl.formatMessage({ id: "feeds.entries_empty", defaultMessage: "No items yet." })}
        </p>
      ) : (
        <ul className="flex flex-col divide-y text-xs">
          {rows.map((row) => {
            const why = entryErrorLabel(intl, row.error) ?? waitReasonLabel(intl, row.wait_reason, row.wait_until);
            return (
              <li key={row.id} className="flex flex-col gap-1 py-2" data-testid="feed-entry-row">
                <div className="flex min-w-0 items-center gap-2">
                  <Badge variant={STATUS_VARIANT[row.status]} size="sm" data-testid="feed-entry-status">
                    {entryStatusLabel(intl, row.status)}
                  </Badge>
                  {row.url ? (
                    <a href={row.url} target="_blank" rel="noopener noreferrer" className="min-w-0 truncate font-medium underline-offset-2 hover:underline pointer-coarse:py-3">
                      {row.title ?? row.url}
                    </a>
                  ) : (
                    <span className="min-w-0 truncate font-medium">{row.title}</span>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-muted-foreground">
                  {why && <span data-testid="feed-entry-why">{why}</span>}
                  {row.post_id && (
                    <Link href={postsListPostUrl(row.post_id)} className="text-spot-text underline underline-offset-2 pointer-coarse:py-3" data-testid="feed-entry-draft">
                      {intl.formatMessage({ id: "feeds.open_draft", defaultMessage: "Open draft" })}
                    </Link>
                  )}
                  {row.session_id && row.status !== "skipped" && (
                    <Link href={`/studio/${row.session_id}`} className="underline underline-offset-2 hover:text-spot-text pointer-coarse:py-3" data-testid="feed-entry-chat">
                      {intl.formatMessage({ id: "feeds.open_chat", defaultMessage: "Studio chat" })}
                    </Link>
                  )}
                  {(row.published_at ?? row.created_at) && (
                    <span className="ml-auto">
                      <TimeAgo date={(row.published_at ?? row.created_at) as string} />
                    </span>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
