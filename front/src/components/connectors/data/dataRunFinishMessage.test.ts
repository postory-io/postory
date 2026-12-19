import { describe, expect, it } from "vitest";
import { createIntl } from "react-intl";

import en from "@/locales/en.json";

import { makeRun } from "./accountDataFixtures";
import {
  AI_APPS_ACTION,
  offersAiApps,
  removedOnXLabel,
  runFailureToast,
  runFinishMessage,
  runFinishToastId,
} from "./dataRunFinishMessage";

const intl = createIntl({ locale: "en", messages: en });

// A finished run as `serialize_run` writes it: every `new_*` a number (0 when
// the stream found nothing) and `credits_charged` settled, never null.
const FINISHED = {
  status: "completed" as const,
  new_posts: 0,
  new_replies: 0,
  new_received_replies: 0,
  credits_charged: 0,
};

describe("runFinishMessage", () => {
  it("lists what each selected stream added and the credits used", () => {
    const run = makeRun({
      ...FINISHED,
      mode: "update",
      streams: ["posts", "replies", "received_replies"],
      new_posts: 12,
      new_replies: 3,
      new_received_replies: 40,
      credits_charged: 4.5,
    });
    expect(runFinishMessage(intl, run)).toBe(
      "Updated · +12 posts · +3 replies · +40 comments · 4.5 credits used",
    );
  });

  it("shows +0 for a selected stream that found nothing, and skips unselected ones", () => {
    const run = makeRun({
      ...FINISHED,
      streams: ["posts", "replies"],
      new_posts: 1,
      new_received_replies: 99, // not selected: never listed
      credits_charged: 1,
    });
    expect(runFinishMessage(intl, run)).toBe("Updated · +1 post · +0 replies · 1 credit used");
  });

  it("says up to date when nothing new came in", () => {
    expect(
      runFinishMessage(intl, makeRun({ ...FINISHED, streams: ["posts"], credits_charged: 1 })),
    ).toBe("Up to date · no new posts · 1 credit used");
    expect(
      runFinishMessage(intl,
        makeRun({ ...FINISHED, streams: ["posts", "replies", "received_replies"] }),
      ),
    ).toBe("Up to date · no new posts, replies or comments");
  });

  it("says a partial run only partly updated", () => {
    const run = makeRun({
      ...FINISHED,
      status: "partial",
      streams: ["posts", "replies"],
      new_posts: 8,
      credits_charged: 2,
    });
    expect(runFinishMessage(intl, run)).toBe("Partly updated · +8 posts · +0 replies · 2 credits used");
  });

  it("drops the credits clause on another user's run or a free one", () => {
    const foreign = makeRun({
      ...FINISHED,
      trigger: "admin",
      streams: ["posts"],
      new_posts: 5,
      credits_charged: 3,
    });
    expect(runFinishMessage(intl, foreign)).toBe("Updated · +5 posts");
    const free = makeRun({ ...FINISHED, streams: ["posts"], new_posts: 5 });
    expect(runFinishMessage(intl, free)).toBe("Updated · +5 posts");
  });

  it("formats large counts and fractional credits the way the app does", () => {
    const run = makeRun({
      ...FINISHED,
      streams: ["posts"],
      new_posts: 1250,
      credits_charged: 3.75,
    });
    expect(runFinishMessage(intl, run)).toBe("Updated · +1,250 posts · 3.75 credits used");
  });

  it("names voice refreshes and removals for what they are", () => {
    expect(
      runFinishMessage(intl,
        makeRun({
          ...FINISHED,
          kind: "voice_refresh",
          mode: "voice_refresh",
          streams: ["posts"],
          new_posts: 2,
          credits_charged: 10,
        }),
      ),
    ).toBe("Writing profile refreshed · +2 posts · 10 credits used");
    expect(runFinishMessage(intl, makeRun({ ...FINISHED, kind: "reset", mode: null }))).toBe(
      "Data removed",
    );
  });

  it("stays silent for failed, cancelled and in-flight runs", () => {
    for (const status of ["failed", "cancelled", "running", "pending"] as const) {
      expect(runFinishMessage(intl, makeRun({ ...FINISHED, status }))).toBeNull();
    }
  });

  it("keys the toast by run so two surfaces share one toast", () => {
    expect(runFinishToastId("run-9")).toBe("account-data-run-run-9");
  });
});

/**
 * A run that went red used to land in silence on the drawer and the Data page,
 * and as a fixed "The import didn't finish" on the accounts list. Both surfaces
 * now build the sentence here, from the same two fields, so a run watched from
 * both places under one toast id can never say two different things.
 */
describe("runFailureToast", () => {
  it("names what failed and why", () => {
    expect(
      runFailureToast(intl, {
        kind: "import",
        mode: "import",
        status: "failed",
        error_code: "fetch_failed",
      }),
    ).toEqual({ tone: "error", message: "Import failed · The platform did not return the data" });
  });

  it("calls a 'new since last import' run an update, like every other surface", () => {
    expect(
      runFailureToast(intl, {
        kind: "import",
        mode: "update",
        status: "failed",
        error_code: "at_capacity",
      })?.message,
    ).toBe("Update failed · provider busy");
  });

  it("names the other run kinds for what they are", () => {
    const failed = (kind: Parameters<typeof runFailureToast>[1]["kind"]) =>
      runFailureToast(intl, { kind, status: "failed", error_code: "internal" })?.message;
    expect(failed("connect")).toBe(
      "First data refresh failed · something went wrong on our side",
    );
    expect(failed("voice_refresh")).toBe(
      "Writing profile refresh failed · something went wrong on our side",
    );
    expect(failed("reset")).toBe(
      "Removing data failed · something went wrong on our side",
    );
    expect(failed("scan")).toBe("Scan failed · something went wrong on our side");
  });

  it("still speaks when the run carries no code at all", () => {
    expect(runFailureToast(intl, { kind: "import", status: "failed" })).toEqual({
      tone: "error",
      message: "Import failed. Open Data to see what happened.",
    });
  });

  it("uses the server's sentence for a code we have no words for", () => {
    expect(
      runFailureToast(intl, {
        kind: "import",
        status: "failed",
        error_code: "brand_new_code",
        error_message: "X returned nothing for this account.",
      })?.message,
    ).toBe("Import failed · X returned nothing for this account.");
  });

  it("reports a cancel neutrally and does not stutter the reason", () => {
    // Every cancelled row the backend writes carries `error_code="cancelled"`.
    expect(
      runFailureToast(intl, { kind: "import", status: "cancelled", error_code: "cancelled" }),
    ).toEqual({ tone: "info", message: "Import cancelled" });
  });

  it("says nothing for a run that has not gone wrong", () => {
    for (const status of ["completed", "partial", "running", "pending"]) {
      expect(runFailureToast(intl, { kind: "import", status })).toBeNull();
    }
  });
});

describe("runFinishMessage · a partial run says why it is only partial", () => {
  it("appends the reason the server gave", () => {
    const run = makeRun({
      ...FINISHED,
      status: "partial",
      streams: ["posts"],
      new_posts: 8,
      credits_charged: 2,
      // The only code that writes a `partial` row (`tasks/x_import.py`).
      error_code: "timeout",
    });
    expect(runFinishMessage(intl, run)).toBe(
      "Partly updated · +8 posts · 2 credits used · timed out",
    );
  });
});

/** Archived items the run hard-deleted because the user deleted them on X. */
describe("runFinishMessage · what was removed because it is gone on X", () => {
  it("names the removed posts before the credits", () => {
    const run = makeRun({
      ...FINISHED,
      streams: ["posts"],
      new_posts: 2,
      removed_posts: 3,
      removed_replies: 0,
      credits_charged: 1,
    });
    expect(runFinishMessage(intl, run)).toBe(
      "Updated · +2 posts · 3 posts deleted on X removed · 1 credit used",
    );
  });

  it("gets singular and mixed nouns right", () => {
    const one = makeRun({ ...FINISHED, streams: ["replies"], removed_replies: 1 });
    expect(runFinishMessage(intl, one)).toBe(
      "Up to date · no new replies · 1 reply deleted on X removed",
    );
    const mixed = removedOnXLabel(intl, { kind: "update", removed_posts: 1, removed_replies: 3 });
    expect(mixed).toBe("4 posts and replies deleted on X removed");
  });

  it("adds nothing when the run removed nothing, or on a reset", () => {
    const run = makeRun({
      ...FINISHED,
      streams: ["posts"],
      removed_posts: 0,
      removed_replies: 0,
    });
    expect(runFinishMessage(intl, run)).toBe("Up to date · no new posts");
    expect(removedOnXLabel(intl, { kind: "import" })).toBeNull();
    expect(removedOnXLabel(intl, { kind: "reset", removed_posts: 5 })).toBeNull();
  });
});

/**
 * The first import's next step. Neither surface can afford a history scan, so
 * both answer "was there an earlier success?" from one field they already hold.
 */
describe("offersAiApps", () => {
  it("offers the AI apps page on a first completed import", () => {
    expect(offersAiApps(makeRun({ status: "completed", kind: "import" }), false)).toBe(
      true,
    );
    expect(offersAiApps(makeRun({ status: "completed", kind: "connect" }), false)).toBe(
      true,
    );
    expect(AI_APPS_ACTION.href).toBe("/settings/ai-apps");
    expect(intl.formatMessage(AI_APPS_ACTION.label)).toBe("Use it in an AI agent");
  });

  it("never offers it twice", () => {
    expect(offersAiApps(makeRun({ status: "completed", kind: "import" }), true)).toBe(
      false,
    );
  });

  it("does not offer it for a run that imported nothing to read", () => {
    expect(
      offersAiApps(makeRun({ status: "completed", kind: "voice_refresh" }), false),
    ).toBe(false);
    expect(offersAiApps(makeRun({ status: "completed", kind: "reset" }), false)).toBe(
      false,
    );
    // A partial import may be missing the very thing the user wanted.
    expect(offersAiApps(makeRun({ status: "partial", kind: "import" }), false)).toBe(
      false,
    );
    expect(offersAiApps(makeRun({ status: "failed", kind: "import" }), false)).toBe(
      false,
    );
  });
});
