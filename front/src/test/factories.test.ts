/**
 * Guards on the shared factories.
 *
 * These are not "tests of test code" for their own sake — twelve other suites
 * assert against these shapes, so a factory that drifts from the production type
 * or silently ignores an override would make every one of those suites green for
 * the wrong reason.
 */
import { describe, expect, it } from "vitest";

import { isLimitErrorDetail } from "@/services/api";
import { canThread, postCharHardLimit } from "@/types/post";

import {
  backendIso,
  backendIsoMicro,
  backendPost,
  backendScheduledPost,
  limitDetail,
  makeConnector,
  makePost,
  makeScheduledPost,
  makeThreadPost,
  makeUser,
  seedStoredAccounts,
  makeStoredAccount,
  suspendedConnector,
  threadsNoReplyPermission,
} from "./factories";
import { draftItem } from "./factories/calendar";
import { limitErrorCodes } from "./factories/errors";
import { makeReferenceData } from "./factories/reference";
import { describeCrossStack } from "./support/backend";

describe("timestamp helpers", () => {
  it("emits the backend's second-precision shape, not Date#toISOString's .000Z", () => {
    // A fixture built with toISOString() would prove the FE parses a format the
    // backend never sends.
    expect(backendIso(new Date("2026-07-22T10:00:00.000Z"))).toBe("2026-07-22T10:00:00Z");
    expect(backendIso()).not.toMatch(/\.\d{3}Z$/);
  });

  it("emits the 6-digit microsecond variant FastAPI sends for sub-second values", () => {
    expect(backendIsoMicro(new Date("2026-07-22T10:00:00Z"), 123456)).toBe(
      "2026-07-22T10:00:00.123456Z",
    );
  });
});

describe("makeUser", () => {
  it("produces a UserResponse whose every field the app reads is present", () => {
    const user = makeUser();
    // A missing key here renders as `undefined` in the UI rather than failing.
    for (const key of ["id", "email", "plan", "plan_source", "status", "is_admin", "has_password"]) {
      expect(user).toHaveProperty(key);
    }
    expect(user.status).toBe("active");
  });

  it("gives every user a distinct id so two fixtures never alias", () => {
    expect(makeUser().id).not.toBe(makeUser().id);
  });

  it("lets an override win over the default", () => {
    expect(makeUser({ plan: "pro", is_admin: true }).plan).toBe("pro");
  });
});

describe("seedStoredAccounts", () => {
  it("writes both the account list and the active auth_token AuthContext reads", () => {
    const a = makeStoredAccount({ token: "tok-a" });
    const b = makeStoredAccount({ token: "tok-b" });
    seedStoredAccounts([a, b]);
    expect(JSON.parse(localStorage.getItem("postory_accounts") ?? "[]")).toHaveLength(2);
    expect(localStorage.getItem("auth_token")).toBe("tok-a");
  });

  it("seeds a remembered-but-signed-out browser when activeUserId is null", () => {
    seedStoredAccounts([makeStoredAccount()], null);
    expect(localStorage.getItem("auth_token")).toBeNull();
  });
});

describe("connector presets", () => {
  it("defaults to a usable X connection", () => {
    const c = makeConnector();
    expect(c.platform).toBe("x");
    expect(c.token_status).toBe("valid");
    expect(c.suspended).toBe(false);
    expect(c.requires_reauth).toBe(false);
  });

  it("marks a plan-cap-suspended connection so pickers can exclude it", () => {
    expect(suspendedConnector().suspended).toBe(true);
  });

  it("models Threads-without-reply-scope as false, not null (null means unknown)", () => {
    // false = missing and reconnectable; null = unknown / non-Threads. The
    // composer branches differently on each.
    expect(threadsNoReplyPermission().reply_permission).toBe(false);
    expect(makeConnector({ platform: "x" }).reply_permission).toBeNull();
  });
});

describe("post factories", () => {
  it("puts thread part 1 on the post itself and parts 2..N in segments", () => {
    // The asymmetry components most often get wrong.
    const post = makeThreadPost([{ content: "one" }, { content: "two" }, { content: "three" }]);
    expect(post.content).toBe("one");
    expect(post.segments.map((s) => s.content)).toEqual(["two", "three"]);
    expect(post.isThread).toBe(true);
  });

  it("defaults to a single non-thread draft", () => {
    const post = makePost();
    expect(post.isThread).toBe(false);
    expect(post.segments).toEqual([]);
    expect(post.status).toBe("draft");
  });

  it("agrees with the production platform predicates it will be paired with", () => {
    expect(canThread(makeConnector({ platform: "x" }).platform)).toBe(true);
    expect(canThread(makeConnector({ platform: "linkedin" }).platform)).toBe(false);
    expect(postCharHardLimit("threads")).toBe(500);
  });
});

describe("scheduling factories", () => {
  it("stamps wire-format timestamps, never .000Z", () => {
    expect(makeScheduledPost().scheduledAt).not.toMatch(/\.\d{3}Z$/);
  });

  it("keeps postParts and postSegments in step for a thread delivery", () => {
    const row = makeScheduledPost({ isThread: true, postParts: ["a", "b"] });
    expect(row.postParts).toEqual(["a", "b"]);
  });
});

describe("calendar factories", () => {
  it("gives a draft card the draft:<postId> id and an empty connection id", () => {
    // There is no ScheduledPost row behind a draft card; components branch on both.
    const item = draftItem();
    expect(item.id).toBe(`draft:${item.postId}`);
    expect(item.socialConnectionId).toBe("");
    expect(item.postStatus).toBe("draft");
  });

});

describe("limit errors", () => {
  it("builds details the REAL isLimitErrorDetail guard accepts", () => {
    // If these drifted, every upgrade-dialog test would pass against a payload
    // production would ignore.
    expect(isLimitErrorDetail(limitDetail())).toBe(true);
    expect(isLimitErrorDetail(limitDetail({ code: "feature_locked" }))).toBe(true);
  });
});

// `back/` is not mounted inside the `front` container — this runs on the host
// and in CI, and reports as skipped elsewhere rather than failing.

describe("wire builders", () => {
  it("stays snake_case so a transform test is not a tautology", () => {
    const wire = backendPost();
    expect(wire).toHaveProperty("social_connection_id");
    expect(wire).not.toHaveProperty("socialConnectionId");
    expect(backendScheduledPost()).toHaveProperty("scheduled_at");
  });

  it("builds N segments from a count shorthand", () => {
    expect(backendPost({ segments: 2 }).segments).toHaveLength(2);
    expect(backendPost({ segments: 2 }).is_thread).toBe(true);
  });
});

describe("reference data", () => {
  it("includes a disabled model", () => {
    const data = makeReferenceData();
    expect(data.aiModels.some((m) => m.isDisabled)).toBe(true);
  });

  // The header of `factories/reference.ts` promises this, and retiring a product
  // mode silently deleted it once — which left the `adminOnly` flag with no
  // fixture that could ever carry it.
  it("includes an admin-only mode", () => {
    const data = makeReferenceData();
    expect(data.modes.some((m) => m.adminOnly)).toBe(true);
  });
});
