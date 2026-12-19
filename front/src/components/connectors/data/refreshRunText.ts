import type { IntlShape, MessageDescriptor } from "react-intl";

import { FOREIGN_RUN_TRIGGERS } from "@/edition/foreignAccess";
import type { AccountDataRun } from "@/types/accountData";

import { runFailureReason } from "./dataRunLabels";

/** Who started a run, as the Activity tab names it (`x_import_runs.trigger`). */
const TRIGGER_LABEL: Record<string, MessageDescriptor> = {
  user: { id: "connectors.activity.trigger.user", defaultMessage: "Manually" },
  analytics: { id: "connectors.activity.trigger.analytics", defaultMessage: "Analytics" },
  chat: { id: "connectors.activity.trigger.chat", defaultMessage: "Chat" },
  mcp: { id: "connectors.activity.trigger.mcp", defaultMessage: "AI agent" },
  mcp_auto: { id: "connectors.activity.trigger.mcp", defaultMessage: "AI agent" },
  connect: { id: "connectors.activity.trigger.connect", defaultMessage: "Connect" },
  auto: { id: "connectors.activity.trigger.auto", defaultMessage: "Automatic" },
  scan: { id: "connectors.activity.trigger.auto", defaultMessage: "Automatic" },
  ...FOREIGN_RUN_TRIGGERS,
};

/** What a run was: a channel refresh, a style profile, or a row from the import days. */
const KIND_LABEL: Record<string, MessageDescriptor> = {
  refresh: { id: "connectors.activity.kind.refresh", defaultMessage: "Data refresh" },
  voice: { id: "connectors.activity.kind.voice", defaultMessage: "Writing profile" },
  voice_refresh: { id: "connectors.activity.kind.voice", defaultMessage: "Writing profile" },
};
const OLD_KIND: MessageDescriptor = { id: "connectors.activity.kind.import", defaultMessage: "Import" };

export function runTriggerLabel(intl: IntlShape, trigger: string): string {
  return intl.formatMessage(TRIGGER_LABEL[trigger] ?? TRIGGER_LABEL.auto);
}

export function runKindLabel(intl: IntlShape, kind: string): string {
  return intl.formatMessage(KIND_LABEL[kind] ?? OLD_KIND);
}

/**
 * What the run did: `42 posts refreshed · 3 new posts · 1 new comment · 2 removed
 * · 1,234 followers` — nothing for a style profile. A refresh that saved
 * nothing new still re-read the posts' numbers and the follower count, so
 * "nothing new" is said only when it did none of these.
 */
export function runFetchedParts(intl: IntlShape, run: AccountDataRun): string[] {
  if (run.kind === "voice" || run.kind === "voice_refresh") return [];
  const parts: string[] = [];
  const refreshed = run.refreshed_posts ?? 0;
  const posts = run.new_posts ?? 0;
  const comments = run.new_received_replies ?? 0;
  const removed = (run.removed_posts ?? 0) + (run.removed_replies ?? 0);
  if (refreshed > 0) {
    parts.push(
      intl.formatMessage(
        {
          id: "connectors.activity.refreshed",
          defaultMessage: "{n, plural, one {{count} post refreshed} other {{count} posts refreshed}}",
        },
        { n: refreshed, count: intl.formatNumber(refreshed) },
      ),
    );
  }
  if (posts > 0) {
    parts.push(
      intl.formatMessage(
        { id: "connectors.activity.posts", defaultMessage: "{n, plural, one {# new post} other {# new posts}}" },
        { n: posts },
      ),
    );
  }
  if (comments > 0) {
    parts.push(
      intl.formatMessage(
        { id: "connectors.activity.comments", defaultMessage: "{n, plural, one {# new comment} other {# new comments}}" },
        { n: comments },
      ),
    );
  }
  if (removed > 0) {
    parts.push(
      intl.formatMessage(
        { id: "connectors.activity.removed", defaultMessage: "{n, plural, one {# removed} other {# removed}}" },
        { n: removed },
      ),
    );
  }
  if (typeof run.followers === "number") {
    parts.push(
      intl.formatMessage(
        {
          id: "connectors.activity.followers",
          defaultMessage: "{n, plural, one {{count} follower} other {{count} followers}}",
        },
        { n: run.followers, count: intl.formatNumber(run.followers) },
      ),
    );
  }
  if (parts.length === 0 && (run.status === "completed" || run.status === "partial")) {
    parts.push(intl.formatMessage({ id: "connectors.activity.nothing_new", defaultMessage: "nothing new" }));
  }
  return parts;
}

/**
 * The toast a finished refresh shows: "Data updated", or
 * "Data partly updated" — nothing about credits or counts (the Activity tab
 * holds those). Null for any status but `completed` / `partial`: a failed run
 * is said by the refresh control's own line.
 */
export function refreshFinishMessage(intl: IntlShape, run: AccountDataRun): string | null {
  if (run.status === "partial") {
    return intl.formatMessage({ id: "connectors.refresh.finished_partly", defaultMessage: "Data partly updated" });
  }
  if (run.status !== "completed") return null;
  return intl.formatMessage({ id: "connectors.refresh.finished", defaultMessage: "Data updated" });
}

/** Why a run went red, or null — `token_expired` included. */
export function runProblemLabel(intl: IntlShape, run: AccountDataRun): string | null {
  if (run.status !== "failed") return null;
  return runFailureReason(intl, run.error_code ?? "internal", run.error_message);
}
