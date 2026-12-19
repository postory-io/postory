import type { IntlShape } from "react-intl";

import {
  ACCOUNT_DATA_STREAMS,
  type AccountDataRun,
  type AccountDataRunKind,
  type AccountDataRunMode,
  type AccountDataStream,
} from "@/types/accountData";
import { isUpdateFetch, runFailureReason, runStreams } from "./dataRunLabels";
import { joinList, streamLabel, streamRows } from "./dataStreamLabels";
import { refreshFinishMessage } from "./refreshRunText";

/**
 * The toast a finished account-data run shows — what THIS run added and what it
 * cost, never the account's totals ("how many new
 * replies/posts … was added and how many credits were used").
 *
 * Shown by the accounts list (`useConnectionsLive`) under `runFinishToastId`,
 * so a run seen twice still shows one toast.
 */

/** `1 credit` / `10 credits` — in the app's language, the noun from the figure. */
function creditsText(intl: IntlShape, credits: number): string {
  const n = Math.round(credits * 100) / 100;
  return intl.formatMessage(
    { id: "connectors.data.credits", defaultMessage: "{n, plural, one {{count} credit} other {{count} credits}}" },
    { n, count: intl.formatNumber(n, { maximumFractionDigits: 2 }) },
  );
}

const NEW_COUNT: Record<AccountDataStream, (run: AccountDataRun) => number | null | undefined> = {
  posts: (run) => run.new_posts,
  replies: (run) => run.new_replies,
  received_replies: (run) => run.new_received_replies,
};

/** `+12 posts` · `+3 replies`. */
function toastCount(intl: IntlShape, stream: AccountDataStream, n: number): string {
  return `+${streamRows(intl, stream, n)}`;
}

/**
 * `3 posts deleted on X removed` · `1 reply deleted on X removed` ·
 * `4 posts and replies deleted on X removed` — what the run pruned because the
 * user deleted it on X. Null when nothing was, so neither surface prints a zero.
 *
 * A `reset` never reads it: "Data removed" already says everything went.
 */
export function removedOnXLabel(
  intl: IntlShape,
  run: Pick<AccountDataRun, "kind" | "removed_posts" | "removed_replies">,
): string | null {
  if (run.kind === "reset") return null;
  const posts = run.removed_posts ?? 0;
  const replies = run.removed_replies ?? 0;
  const total = posts + replies;
  if (total <= 0) return null;
  const values = { count: intl.formatNumber(total), n: total };
  if (posts > 0 && replies > 0)
    return intl.formatMessage(
      { id: "connectors.data_drawer.removed_on_x.both", defaultMessage: "{count} posts and replies deleted on X removed" },
      values,
    );
  if (posts > 0)
    return intl.formatMessage(
      {
        id: "connectors.data_drawer.removed_on_x.posts",
        defaultMessage: "{count} {n, plural, one {post} other {posts}} deleted on X removed",
      },
      values,
    );
  return intl.formatMessage(
    {
      id: "connectors.data_drawer.removed_on_x.replies",
      defaultMessage: "{count} {n, plural, one {reply} other {replies}} deleted on X removed",
    },
    values,
  );
}

export function runFinishToastId(runId: string): string {
  return `account-data-run-${runId}`;
}

function headline(intl: IntlShape, run: AccountDataRun, nothingNew: boolean): string {
  if (run.status === "partial")
    return intl.formatMessage({ id: "connectors.data_drawer.finish.partial", defaultMessage: "Partly updated" });
  if (run.kind === "voice_refresh")
    return intl.formatMessage({ id: "connectors.data_drawer.history.voice_refreshed", defaultMessage: "Writing profile refreshed" });
  if (run.kind === "connect")
    return intl.formatMessage({ id: "connectors.data_drawer.finish.account_ready", defaultMessage: "Channel ready" });
  return nothingNew
    ? intl.formatMessage({ id: "connectors.data_drawer.finish.up_to_date", defaultMessage: "Up to date" })
    : intl.formatMessage({ id: "connectors.data_drawer.finish.updated", defaultMessage: "Updated" });
}

/**
 * `Updated · +12 posts · +3 replies · +4 replies to your posts · 4.5 credits used`
 * `Up to date · no new posts · 1 credit used`
 * `Partly updated · +8 posts · +0 replies · 2 credits used`
 * `Updated · +2 posts · 3 posts deleted on X removed · 1 credit used`
 *
 * Null for any status but `completed` / `partial`: a failed run keeps each
 * surface's own error handling and a cancelled one is the user's own doing.
 *
 * - Only the streams the run selected are listed, and a selected stream that
 *   found nothing reads `+0` (`runStreams` is the selection, the same helper the
 *   history row uses).
 * - No credits clause on a run by another user than the owner (billed to nobody) or a zero charge.
 *   `credits_charged` only, never `credit_budget`: the budget is a ceiling, and
 *   this line says "used".
 */
export function runFinishMessage(intl: IntlShape, run: AccountDataRun): string | null {
  if (run.status !== "completed" && run.status !== "partial") return null;
  // A refresh says what it re-read too, not only what was new.
  if (run.kind === "refresh") return refreshFinishMessage(intl, run);

  const parts: string[] = [];
  if (run.kind === "reset") {
    parts.push(
      run.status === "partial"
        ? intl.formatMessage({ id: "connectors.data_drawer.finish.partly_removed", defaultMessage: "Data partly removed" })
        : intl.formatMessage({ id: "connectors.data_drawer.finish.removed", defaultMessage: "Data removed" }),
    );
  } else {
    const selected = runStreams(run);
    const picked = ACCOUNT_DATA_STREAMS.filter((stream) => selected[stream]);
    const counts = picked.map((stream) => NEW_COUNT[stream](run) ?? 0);
    const nothingNew = counts.every((n) => n === 0);
    parts.push(headline(intl, run, nothingNew));
    if (nothingNew) {
      const names = picked.map((stream) => streamLabel(intl, stream));
      const list = names.length > 0 ? joinList(intl, names, "or") : streamLabel(intl, "posts");
      parts.push(intl.formatMessage({ id: "connectors.data_drawer.finish.no_new", defaultMessage: "no new {list}" }, { list }));
    } else {
      picked.forEach((stream, index) => {
        parts.push(toastCount(intl, stream, counts[index]));
      });
    }
    const removed = removedOnXLabel(intl, run);
    if (removed) parts.push(removed);
  }

  const charged = run.credits_charged ?? 0;
  if (run.trigger !== "admin" && charged > 0) {
    parts.push(
      intl.formatMessage(
        { id: "connectors.data_drawer.credits_used", defaultMessage: "{credits} used" },
        { credits: creditsText(intl, charged) },
      ),
    );
  }
  // A `partial` run IS a failure that kept what it got — `timeout` is the only
  // code that writes one (`tasks/x_import.py`), and a toast that says "Partly
  // updated" without saying why leaves the user with nothing to act on.
  const reason = runFailureReason(intl, run.error_code, run.error_message);
  if (reason) parts.push(reason);
  return parts.join(" · ");
}

/** The run's own noun, so the sentence names what actually stopped. */
type RunNoun = "connect" | "voice_refresh" | "reset" | "scan" | "update" | "import";

function runNoun(run: { kind: AccountDataRunKind; mode?: AccountDataRunMode | null }): RunNoun {
  if (run.kind === "connect" || run.kind === "voice_refresh" || run.kind === "reset" || run.kind === "scan")
    return run.kind;
  return isUpdateFetch(run) ? "update" : "import";
}

/** `Import cancelled` · `Voice refresh cancelled`; `reason` tails it when given. */
function cancelledText(intl: IntlShape, noun: RunNoun): string {
  switch (noun) {
    case "connect":
      return intl.formatMessage({ id: "connectors.data_drawer.cancelled.connect", defaultMessage: "First data refresh cancelled" });
    case "voice_refresh":
      return intl.formatMessage({ id: "connectors.data_drawer.cancelled.voice_refresh", defaultMessage: "Writing profile refresh cancelled" });
    case "reset":
      return intl.formatMessage({ id: "connectors.data_drawer.cancelled.reset", defaultMessage: "Removing data cancelled" });
    case "scan":
      return intl.formatMessage({ id: "connectors.data_drawer.cancelled.scan", defaultMessage: "Scan cancelled" });
    case "update":
      return intl.formatMessage({ id: "connectors.data_drawer.cancelled.update", defaultMessage: "Update cancelled" });
    case "import":
      return intl.formatMessage({ id: "connectors.data_drawer.cancelled.import", defaultMessage: "Import cancelled" });
  }
}

/** `Import failed` · `Scan failed`. */
function failedText(intl: IntlShape, noun: RunNoun): string {
  switch (noun) {
    case "connect":
      return intl.formatMessage({ id: "connectors.data_drawer.failed.connect", defaultMessage: "First data refresh failed" });
    case "voice_refresh":
      return intl.formatMessage({ id: "connectors.data_drawer.failed.voice_refresh", defaultMessage: "Writing profile refresh failed" });
    case "reset":
      return intl.formatMessage({ id: "connectors.data_drawer.failed.reset", defaultMessage: "Removing data failed" });
    case "scan":
      return intl.formatMessage({ id: "connectors.data_drawer.failed.scan", defaultMessage: "Scan failed" });
    case "update":
      return intl.formatMessage({ id: "connectors.data_drawer.failed.update", defaultMessage: "Update failed" });
    case "import":
      return intl.formatMessage({ id: "connectors.data_drawer.failed.import", defaultMessage: "Import failed" });
  }
}

/**
 * The shape a finished run needs to explain itself. The accounts list reads it
 * off the card digest (`last_error_code` / `last_error_message` beside the
 * in-flight run's `kind` / `mode`); the drawer and the Data page read it off the
 * run row. Both therefore produce the SAME sentence for the same run, which is
 * what makes sharing `runFinishToastId` safe.
 */
export interface RunOutcomeInput {
  kind: AccountDataRunKind;
  mode?: AccountDataRunMode | null;
  error_code?: string | null;
  error_message?: string | null;
}

export interface RunFailureToast {
  /** `error` is a red run; a cancel is the user's own doing, so it is neutral. */
  tone: "error" | "info";
  message: string;
}

/**
 * `Import failed · The platform did not return the data` · `Voice refresh cancelled`.
 *
 * Null for anything but `failed` / `cancelled`: a completed or partial run is
 * `runFinishMessage`'s, and an in-flight one has nothing to say yet.
 *
 * A failure with no code and no server sentence still toasts — silence after a
 * red run is the defect this exists for — and points at the one place that can
 * tell the user more.
 */
export function runFailureToast(
  intl: IntlShape,
  run: RunOutcomeInput & { status: string },
): RunFailureToast | null {
  const noun = runNoun(run);
  const reason = runFailureReason(intl, run.error_code, run.error_message);
  if (run.status === "cancelled") {
    // The reason IS "cancelled" on every cancelled row we write — read off the
    // code, not the words; repeating it after the headline would read as a stutter.
    const head = cancelledText(intl, noun);
    return {
      tone: "info",
      message: reason && run.error_code !== "cancelled" ? `${head} · ${reason}` : head,
    };
  }
  if (run.status !== "failed") return null;
  const head = failedText(intl, noun);
  return {
    tone: "error",
    message: reason
      ? `${head} · ${reason}`
      : intl.formatMessage(
          { id: "connectors.data_drawer.failed.open_data", defaultMessage: "{head}. Open Data to see what happened." },
          { head },
        ),
  };
}

/**
 * The next step after an account's data first lands: the archive is only worth
 * anything once something reads it, and the AI apps page is where that starts.
 *
 * Sonner's `action` takes the click, so the href travels beside the label and
 * each surface pushes it with its own router.
 */
export const AI_APPS_ACTION = {
  label: { id: "connectors.data_drawer.finish.ai_apps", defaultMessage: "Use it in an AI agent" },
  href: "/settings/ai-apps",
} as const;

/**
 * Is this the connection's FIRST completed import — the one finish that earns
 * the `/settings/ai-apps` action?
 *
 * `hadEarlierSuccess` is the only thing either surface can answer cheaply, and
 * both answer it from ONE field they already hold: the drawer from
 * `summary.last_run` (the newest terminal run, read before this one landed) and
 * the accounts list from the card digest's `last_status`, snapshotted while the
 * run was still in flight. Neither is a history scan, and neither costs a
 * request.
 *
 * A voice refresh and a reset are excluded: neither is an import, and neither
 * leaves the user with new data to point an AI app at.
 */
export function offersAiApps(
  run: Pick<AccountDataRun, "kind" | "status">,
  hadEarlierSuccess: boolean,
): boolean {
  if (hadEarlierSuccess) return false;
  if (run.status !== "completed") return false;
  return run.kind !== "voice_refresh" && run.kind !== "reset";
}
