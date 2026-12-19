import { describe, expect, it } from "vitest";
import { createIntl } from "react-intl";

import en from "@/locales/en.json";

import { makeRun } from "./accountDataFixtures";
import { runFailureReason, runStreams } from "./dataRunLabels";
import { runFinishMessage } from "./dataRunFinishMessage";
import {
  refreshFinishMessage,
  runFetchedParts,
  runKindLabel,
  runProblemLabel,
  runTriggerLabel,
} from "./refreshRunText";

const intl = createIntl({ locale: "en", messages: en });

describe("runStreams", () => {
  it("prefers the run's own streams field, then result_json, then the counters", () => {
    expect(runStreams(makeRun({ streams: ["posts", "received_replies"] }))).toEqual({
      posts: true, replies: false, received_replies: true,
    });
    expect(runStreams(makeRun({ streams: [], result_json: { streams: ["replies"] } }))).toEqual({
      posts: false, replies: true, received_replies: false,
    });
    expect(
      runStreams(makeRun({ requested_posts: 0, requested_replies: 0, new_posts: 0, new_replies: 0, progress: null })),
    ).toEqual({ posts: true, replies: true, received_replies: false });
  });
});

describe("the Activity tab's run text", () => {
  it("names who started the run, the old triggers included", () => {
    expect(runTriggerLabel(intl, "user")).toBe("Manually");
    expect(runTriggerLabel(intl, "analytics")).toBe("Analytics");
    expect(runTriggerLabel(intl, "chat")).toBe("Chat");
    expect(runTriggerLabel(intl, "mcp")).toBe("AI agent");
    expect(runTriggerLabel(intl, "connect")).toBe("Connect");
    expect(runTriggerLabel(intl, "auto")).toBe("Automatic");
    expect(runTriggerLabel(intl, "some_future_trigger")).toBe("Automatic");
  });


  it("names a refresh, a writing profile and the import days' rows", () => {
    expect(runKindLabel(intl, "refresh")).toBe("Data refresh");
    expect(runKindLabel(intl, "voice")).toBe("Writing profile");
    expect(runKindLabel(intl, "update")).toBe("Import");
  });

  it("says what came back, and nothing new when nothing did", () => {
    const run = makeRun({ kind: "refresh", status: "completed", new_posts: 3, new_received_replies: 1, removed_posts: 2 });
    expect(runFetchedParts(intl, run)).toEqual(["3 new posts", "1 new comment", "2 removed"]);
    expect(runFetchedParts(intl, makeRun({ kind: "refresh", status: "completed", new_posts: 0 }))).toEqual(["nothing new"]);
    expect(runFetchedParts(intl, makeRun({ kind: "voice", status: "completed", new_posts: 5 }))).toEqual([]);
  });

  it("says what a refresh with nothing new still did: posts re-read and the follower count", () => {
    const run = makeRun({ kind: "refresh", status: "completed", new_posts: 0, refreshed_posts: 42, followers: 1234 });
    expect(runFetchedParts(intl, run)).toEqual(["42 posts refreshed", "1,234 followers"]);
  });

  it("tells a dead token to reconnect, and stays quiet on a run that did not fail", () => {
    expect(runProblemLabel(intl, makeRun({ status: "failed", error_code: "token_expired" }))).toBe("reconnect the channel");
    expect(runProblemLabel(intl, makeRun({ status: "completed", error_code: "token_expired" }))).toBeNull();
  });
});

describe("runFailureReason", () => {
  it("gives our own words for every code the backend actually writes", () => {
    expect(runFailureReason(intl, "account_suspended")).toBe("X has suspended this account");
    expect(runFailureReason(intl, "at_capacity")).toBe("provider busy");
    expect(runFailureReason(intl, "cancelled")).toBe("cancelled");
    expect(runFailureReason(intl, "enqueue_failed")).toBe("could not start");
    expect(runFailureReason(intl, "fetch_failed")).toBe("The platform did not return the data");
    expect(runFailureReason(intl, "internal")).toBe("something went wrong on our side");
    // Two codes, one meaning: `stale` is the reaper's, `timeout` the Celery
    // soft limit's, and a user cannot act on the difference.
    expect(runFailureReason(intl, "stale")).toBe("timed out");
    expect(runFailureReason(intl, "timeout")).toBe("timed out");
  });

  it("speaks for the one code that is a refusal rather than a run", () => {
    // `routes/x_data.py` returns it as a 400 detail; no run row ever carries it.
    expect(runFailureReason(intl, "x_user_id_missing")).toBe("reconnect this X channel");
  });

  it("falls back to the server's own sentence for a code we do not know", () => {
    expect(runFailureReason(intl, "http_429", "X rate-limited us. Try again shortly.")).toBe(
      "X rate-limited us. Try again shortly.",
    );
    expect(runFailureReason(intl, "some_future_code", "  Something specific.  ")).toBe(
      "Something specific.",
    );
  });

  it("humanises an unknown code rather than printing snake_case at a user", () => {
    expect(runFailureReason(intl, "some_future_code")).toBe("some future code");
    expect(runFailureReason(intl, "some_future_code", "   ")).toBe("some future code");
  });

  it("is null when the run has nothing to explain", () => {
    expect(runFailureReason(intl, null, null)).toBeNull();
    expect(runFailureReason(intl, undefined)).toBeNull();
    expect(runFailureReason(intl, "", "ignored because there is no failure")).toBeNull();
  });
});

describe("the refresh toasts", () => {
  const run = (over = {}) =>
    makeRun({
      kind: "refresh", status: "completed", new_posts: 2, new_received_replies: 3,
      refreshed_posts: 42, followers: 1234, credits_charged: 1, ...over,
    });

  it("says a finished refresh updated the data, and nothing else", () => {
    expect(refreshFinishMessage(intl, run())).toBe("Data updated");
    expect(refreshFinishMessage(intl, run({ credits_charged: 0, new_posts: 0, new_received_replies: 0 }))).toBe(
      "Data updated",
    );
    expect(refreshFinishMessage(intl, run({ status: "partial", error_code: "timeout" }))).toBe("Data partly updated");
    // The accounts list's toast says the same for the same run.
    expect(runFinishMessage(intl, run())).toBe("Data updated");
  });

  it("stays quiet on a failure", () => {
    expect(refreshFinishMessage(intl, run({ status: "failed", error_code: "internal" }))).toBeNull();
  });
});
