import type { AccountDataStream } from "@/types/accountData";

/**
 * One run of the account-data lifecycle — the row `GET /data/runs` lists and
 * `GET /data/runs/{id}` details, plus the enums that describe it.
 *
 * Split out of `accountData.ts` on the run seam: a pure move, no
 * shape changed. `accountData.ts` re-exports everything here, so importers keep
 * reading these names from either module.
 *
 * The one import is `AccountDataStream`, and it is `import type` on purpose:
 * `accountData.ts` re-exports this module's values (`ACTIVE_RUN_STATUSES`,
 * `isRunActive`), so a value import back the other way would be a real runtime
 * cycle. A type import is erased and cannot be.
 */

export type AccountDataRunKind =
  | "refresh"
  | "voice"
  | "connect"
  | "import"
  | "update"
  | "scan"
  | "voice_refresh"
  | "reset";

/**
 * Who asked for the run (`x_import_runs.trigger`): the "Refresh now" button
 * (`user`), the Analytics page opening on stale data (`analytics`), the
 * Postory Agent (`chat`), an AI app (`mcp`), the free refresh at connect
 * (`connect`), another user than the owner (`admin`, never charged). `auto`, `mcp_auto` and `scan`
 * are rows from before 2026-11-21.
 */
export type AccountDataRunTrigger =
  | "user"
  | "analytics"
  | "chat"
  | "mcp"
  | "connect"
  | "admin"
  | "auto"
  | "mcp_auto"
  | "scan";

/**
 * `import` looks at the last N items of a stream and saves the ones we do not
 * hold; `update` walks from the head until it reaches saved items. There is no
 * stored cursor and nothing resumes.
 */
export type AccountDataRunMode = "import" | "update" | "voice_refresh";

export type AccountDataRunStatus =
  | "pending"
  | "running"
  | "completed"
  | "partial"
  | "failed"
  | "cancelled";

export interface AccountDataRunProgress {
  step: string | null;
  /** 0–100. Null before the worker has anything to divide by. */
  pct: number | null;
  pages: number | null;
  posts: number | null;
  replies: number | null;
  /** Optional: an older row may not carry it. */
  received_replies?: number | null;
}

export interface AccountDataRun {
  id: string;
  kind: AccountDataRunKind;
  trigger: AccountDataRunTrigger;
  mode: AccountDataRunMode | null;
  status: AccountDataRunStatus;
  requested_posts: number | null;
  requested_replies: number | null;
  progress: AccountDataRunProgress | null;
  new_posts: number | null;
  new_replies: number | null;
  requested_received_replies?: number | null;
  new_received_replies?: number | null;
  /**
   * Archived posts / replies this run hard-deleted because the user deleted
   * them on X — only inside the stretch of timeline the run walked. Never
   * billed. Optional: a server that predates the prune sends neither key.
   */
  removed_posts?: number | null;
  removed_replies?: number | null;
  /** Held posts whose numbers this run re-read (a refresh); 0 on older rows. */
  refreshed_posts?: number | null;
  /** The follower count this refresh recorded; null when it read none. */
  followers?: number | null;
  /** Held at create; the ceiling of what this run can cost. */
  credit_budget: number | null;
  /** Settled on a terminal status; null while in flight. */
  credits_charged: number | null;
  error_code: string | null;
  /** The scan or audit a `scan` row came from. */
  source_id: string | null;
  /**
   * Which tool caused the run: `audit`, `recovery` or `scan` (rows made by a
   * tool that started a scan), or null on a run the user or the scheduler
   * started directly. On the list as well as the
   * detail route — it is what `runTitle` names the row after.
   *
   * A plain `string` and not a union on purpose: a new tool can start feeding
   * the archive at any time, and `runTitle` has to keep the row readable on the
   * day it does.
   */
  source_kind: string | null;
  /**
   * Which streams the run was CREATED for, in drawer order — the selection the
   * user ticked, which no other field on the row can state: both `requested_*`
   * are 0 on every `new` run whatever was chosen.
   *
   * On the list as well as the detail route, deliberately: `result_json` never
   * leaves `GET /data/runs/{id}`, so the history row would otherwise have to
   * infer the selection from the counters and claim a stream the run never
   * walked. Null on a run created before the field existed — `runStreams` falls
   * back to that inference there, and only there.
   */
  streams: AccountDataStream[] | null;
  /**
   * Why the run went red, in the user's own words. On the LIST as well as the
   * detail route — the history row is where a failure is read, and
   * it never asks for the detail payload. Optional: a response from a server
   * that predates the move carries it on the detail route only.
   */
  error_message?: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  /** Detail route only (`GET /data/runs/{id}`); the list omits them. */
  result_json?: Record<string, unknown> | null;
  cancel_requested?: boolean;
}

/** Statuses that mean the worker still owns the run. */
export const ACTIVE_RUN_STATUSES: readonly AccountDataRunStatus[] = ["pending", "running"];

export function isRunActive(run: AccountDataRun | null | undefined): boolean {
  return !!run && ACTIVE_RUN_STATUSES.includes(run.status);
}
