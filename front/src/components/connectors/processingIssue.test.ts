/**
 * A connection's sync warning reaches the user in their language,
 * from its code — never the English text the back stores, and never a raw
 * exception.
 */
import { createIntl } from "react-intl";
import { describe, expect, it } from "vitest";

import en from "@/locales/en.json";

import { knownProcessingIssueText, processingIssueText } from "./processingIssue";

const throwOnError = (err: unknown) => {
  throw err;
};
const intlEn = createIntl({ locale: "en", messages: en as Record<string, string>, onError: throwOnError });

// Every code back/app/services/connection_processing_issue.py can write except
// `internal` (its unit test pins the same set).
const CODES = [
  "analysis_interrupted",
  "x_user_unavailable", "x_user_unavailable_stale",
  "x_posts_fetch_failed_empty", "x_posts_fetch_failed_stale",
  "x_posts_partial_user_unavailable", "x_posts_partial", "x_replies_stale",
  "threads_token_expired", "threads_followers_stale",
  "threads_posts_fetch_failed_empty", "threads_posts_fetch_failed_stale",
  "threads_post_insights_partial", "threads_reply_metrics_partial",
  "threads_replies_partial", "threads_replies_failed",
  "bluesky_posts_fetch_failed", "bluesky_posts_partial", "bluesky_profile_stale",
  "connect_cancelled", "connect_failed", "connect_user_unavailable",
  "connect_token_expired", "connect_fetch_failed", "connect_streams_failed",
  "connect_at_capacity", "connect_plan_limit", "connect_start_failed",
  "connect_import_running", "connect_account_suspended",
];

const RAW = "psycopg2.OperationalError: server closed the connection unexpectedly";
const GENERIC_ERROR = (en as Record<string, string>)["connectors.processing_issue.generic_error"];
const GENERIC_WARNING = (en as Record<string, string>)["connectors.processing_issue.generic_warning"];

function conn(code: string | null, status = "completed", platform = "threads") {
  return { platform, processing_status: status, processing_error: RAW, processing_error_code: code };
}

describe("every known code", () => {
  it.each(CODES)("%s has its own message", (code) => {
    const key = `connectors.processing_issue.${code}`;
    expect((en as Record<string, string>)[key]).toBeTruthy();

    const enText = processingIssueText(intlEn, conn(code));
    expect(enText).not.toBe(GENERIC_WARNING);
    expect(enText).not.toContain(RAW);
    expect(enText).not.toMatch(/\{platform\}/);
  });

  it("fills the platform name in", () => {
    expect(processingIssueText(intlEn, conn("connect_fetch_failed", "error", "bluesky"))).toBe(
      "Could not fetch this channel's posts from Bluesky.",
    );
  });
});

describe("codes the front does not know", () => {
  it("reads `internal` and an unknown code as the generic message, never the stored text", () => {
    expect(processingIssueText(intlEn, conn("internal", "error"))).toBe(GENERIC_ERROR);
    expect(processingIssueText(intlEn, conn("some_future_code", "error"))).toBe(GENERIC_ERROR);
    expect(processingIssueText(intlEn, conn("some_future_code", "completed"))).toBe(GENERIC_WARNING);
  });
});

describe("several warnings", () => {
  it("joins them in order and says the generic one once", () => {
    const text = processingIssueText(
      intlEn,
      conn("threads_followers_stale,unknown_a,threads_replies_failed,unknown_b"),
    );
    expect(text).toBe(
      [
        "Could not refresh your Threads follower count. Follower-based numbers, like engagement rate, may be out of date.",
        "Some of this channel's data could not be refreshed on the last sync.",
        "Could not refresh Threads replies. Your saved replies may be out of date.",
      ].join(" "),
    );
  });
});

describe("rows written before codes existed", () => {
  it("fall back to the stored text only when there is no code", () => {
    expect(processingIssueText(intlEn, conn(null))).toBe(RAW);
    expect(processingIssueText(intlEn, { ...conn(null), processing_error: null })).toBeNull();
  });
});

describe("knownProcessingIssueText", () => {
  it("gives only the known codes' words, else null", () => {
    expect(knownProcessingIssueText(intlEn, conn("connect_account_suspended", "error", "x"))).toBeTruthy();
    expect(knownProcessingIssueText(intlEn, conn("internal,some_future_code", "error"))).toBeNull();
    expect(knownProcessingIssueText(intlEn, conn(null, "error"))).toBeNull();
  });
});
