import type { IntlShape, MessageDescriptor } from "react-intl";

import {
  ACCOUNT_DATA_STREAMS,
  type AccountDataRun,
  type AccountDataRunKind,
  type AccountDataRunMode,
  type AccountDataStream,
} from "@/types/accountData";

/**
 * Whether a run fetched "what's new" (an update) rather than "the last N" (an
 * import). `mode` decides; `kind` is the fallback for rows written before the
 * 2026-09-11 rename, which carry no `mode`. Past runs only: a refresh is
 * neither.
 *
 * The narrow shape on purpose: the accounts list's `data_summary.active_run`
 * is only `{id, kind, mode, pct}` and has to be answerable too.
 */
export function isUpdateFetch(run: {
  kind: AccountDataRunKind;
  mode?: AccountDataRunMode | null;
}): boolean {
  if (run.mode) return run.mode === "update";
  return run.kind === "update";
}

/**
 * `requested_<stream>` / `new_<stream>` as a number, `null` for an explicit
 * null (an unbounded walk), `undefined` for a key the row does not carry.
 */
function counter(
  run: AccountDataRun,
  prefix: "requested" | "new",
  stream: AccountDataStream,
): number | null | undefined {
  const value = (run as unknown as Record<string, unknown>)[`${prefix}_${stream}`];
  if (value === null) return null;
  return typeof value === "number" ? value : undefined;
}

function progressFor(run: AccountDataRun, stream: AccountDataStream): number | null {
  const value = (run.progress as unknown as Record<string, unknown> | null | undefined)?.[stream];
  return typeof value === "number" ? value : null;
}

/**
 * Which streams a run walked: `run.streams` (on the base payload), else the
 * detail's `result_json.streams`, else what its counters show — and posts and
 * replies when nothing on the row says, the historical default.
 */
export function runStreams(run: AccountDataRun): Record<AccountDataStream, boolean> {
  const fromList = (list: readonly unknown[]): Record<AccountDataStream, boolean> =>
    Object.fromEntries(
      ACCOUNT_DATA_STREAMS.map((stream) => [stream, list.includes(stream)]),
    ) as Record<AccountDataStream, boolean>;

  if (Array.isArray(run.streams) && run.streams.length > 0) return fromList(run.streams);
  const declared = (run.result_json as { streams?: unknown } | null | undefined)?.streams;
  if (Array.isArray(declared) && declared.length > 0) return fromList(declared);

  const inferred = Object.fromEntries(
    ACCOUNT_DATA_STREAMS.map((stream) => {
      const requested = counter(run, "requested", stream);
      return [
        stream,
        // `null` requested = an unbounded walk of that stream, which is how an
        // update run declares it. An ABSENT key (a legacy row) proves nothing.
        requested === null ||
          (requested ?? 0) > 0 ||
          (counter(run, "new", stream) ?? 0) > 0 ||
          (progressFor(run, stream) ?? 0) > 0,
      ];
    }),
  ) as Record<AccountDataStream, boolean>;
  if (ACCOUNT_DATA_STREAMS.some((stream) => inferred[stream])) return inferred;
  return { posts: true, replies: true, received_replies: false };
}

/**
 * `error_code` → the words we show. The keys are the codes the backend writes
 * (`x_data` and `tasks/x_import.py`); `x_user_id_missing` is a 400 detail code
 * (`routes/x_data.py`), kept so that refusal reads in words too.
 */
const ERROR_LABEL: Record<string, MessageDescriptor> = {
  account_suspended: {
    id: "connectors.data_line.error.account_suspended",
    defaultMessage: "X has suspended this account",
  },
  at_capacity: { id: "connectors.data_line.error.at_capacity", defaultMessage: "provider busy" },
  cancelled: { id: "connectors.data_line.error.cancelled", defaultMessage: "cancelled" },
  enqueue_failed: { id: "connectors.data_line.error.enqueue_failed", defaultMessage: "could not start" },
  fetch_failed: { id: "connectors.data_line.error.fetch_failed", defaultMessage: "The platform did not return the data" },
  internal: { id: "connectors.data_line.error.internal", defaultMessage: "something went wrong on our side" },
  stale: { id: "connectors.data_line.error.timed_out", defaultMessage: "timed out" },
  timeout: { id: "connectors.data_line.error.timed_out", defaultMessage: "timed out" },
  // A Threads token Meta refused (`platform_run.TOKEN_EXPIRED`).
  token_expired: { id: "connectors.data_line.error.token_expired", defaultMessage: "reconnect the channel" },
  x_user_id_missing: {
    id: "connectors.data_line.error.x_user_id_missing",
    defaultMessage: "reconnect this X channel",
  },
};

/** Our own words for a code we know, and nothing at all for one we do not. */
export function runErrorLabel(intl: IntlShape, code: string | null | undefined): string | null {
  if (!code) return null;
  const label = ERROR_LABEL[code];
  return label ? intl.formatMessage(label) : null;
}

/**
 * Why a run went red, in words a user can read: our label for a known code; for
 * an unknown one, in English the server's own sentence, else the code humanised,
 * and in any other language a generic line, never raw English. No code = no
 * failure, whatever else the row carries.
 */
export function runFailureReason(
  intl: IntlShape,
  code: string | null | undefined,
  message?: string | null,
): string | null {
  if (!code) return null;
  const label = runErrorLabel(intl, code);
  if (label) return label;
  if (!intl.locale.toLowerCase().startsWith("en")) {
    return intl.formatMessage({ id: "connectors.data_line.error.unknown", defaultMessage: "something went wrong" });
  }
  const sentence = message?.trim();
  return sentence ? sentence : code.replace(/_/g, " ");
}
