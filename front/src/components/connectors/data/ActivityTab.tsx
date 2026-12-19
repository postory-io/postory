"use client";

import { Loader2 } from "lucide-react";
import { useIntl } from "react-intl";

import { RunStatusPill } from "@/components/tools/HistorySection";
import { Button } from "@/components/ui/button";
import { useAccountDataRuns } from "@/hooks/useAccountDataRuns";
import { cn } from "@/lib/utils";
import type { AccountDataRun } from "@/types/accountData";

import { PostSkeletonRows } from "../ConnectorPostItem";
import { shortDay, clockTime } from "./refreshTime";
import { runCostLabels } from "@/components/connectors/data/refreshPrice";
import {
  runFetchedParts,
  runKindLabel,
  runProblemLabel,
  runTriggerLabel,
} from "./refreshRunText";

export interface ActivityTabProps {
  connectionId: string;
  /** Bumped when a refresh lands, so its row shows. */
  reloadToken?: number;
  enabled?: boolean;
}

/**
 * Every run on this channel, newest first (plan: "…"): when, who
 * started it, what it brought back, what it cost.
 */
export function ActivityTab({ connectionId, reloadToken = 0, enabled = true }: ActivityTabProps) {
  const intl = useIntl();
  const history = useAccountDataRuns(connectionId, { enabled, reloadToken });

  if (history.loading && history.runs.length === 0) return <PostSkeletonRows />;

  if (history.error && history.runs.length === 0) {
    return (
      <div role="alert" className="space-y-3 px-5 py-12 text-center">
        <p className="text-sm text-muted-foreground">
          {intl.formatMessage({ id: "connectors.activity.load_failed", defaultMessage: "Couldn’t load activity." })}
        </p>
        <Button variant="outline" size="sm" onClick={history.reload}>
          {intl.formatMessage({ id: "connectors.data.try_again", defaultMessage: "Try again" })}
        </Button>
      </div>
    );
  }

  if (history.runs.length === 0) {
    return (
      <p className="px-5 py-12 text-center text-sm text-muted-foreground" data-testid="activity-empty">
        {intl.formatMessage({
          id: "connectors.activity.empty",
          defaultMessage: "No refreshes yet.",
        })}
      </p>
    );
  }

  return (
    <div data-testid="activity-list">
      <ul className="divide-y divide-border">
        {history.runs.map((run) => (
          <ActivityRow key={run.id} run={run} />
        ))}
      </ul>
      {history.hasMore && (
        <div className="py-3 text-center">
          <Button variant="ghost" size="sm" onClick={history.loadMore} disabled={history.loadingMore}>
            {history.loadingMore && <Loader2 className="size-3.5 animate-spin" />}
            {intl.formatMessage({ id: "connectors.activity.load_more", defaultMessage: "Load more" })}
          </Button>
        </div>
      )}
    </div>
  );
}

function ActivityRow({ run }: { run: AccountDataRun }) {
  const intl = useIntl();
  const stamp = run.started_at ?? run.created_at;
  const fetched = runFetchedParts(intl, run);
  const problem = runProblemLabel(intl, run);
  const meta = [runTriggerLabel(intl, run.trigger), ...fetched, ...runCostLabels(intl, run)];
  return (
    <li className="flex items-start gap-3 px-5 py-3" data-testid="activity-row" data-trigger={run.trigger}>
      <div className="min-w-0 flex-1">
        <div className="flex items-center justify-between gap-2">
          <p className="truncate text-sm font-medium text-foreground">{runKindLabel(intl, run.kind)}</p>
          <RunStatusPill status={run.status} />
        </div>
        <p className="mt-0.5 text-xs leading-relaxed tabular-nums text-muted-foreground">
          <span suppressHydrationWarning>
            {shortDay(intl, stamp)}, {clockTime(intl, stamp)}
          </span>
          {" · "}
          {meta.join(" · ")}
        </p>
        {problem && <p className={cn("mt-0.5 text-xs leading-relaxed text-wait-text")}>{problem}</p>}
      </div>
    </li>
  );
}
