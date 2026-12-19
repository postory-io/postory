import { createIntl } from "react-intl";
import { describe, expect, it } from "vitest";

import en from "@/locales/en.json";
import {
  moveImpactAction,
  moveImpactBody,
  moveImpactTitle,
  moveIsSilent,
  moveToDraftsImpact,
  survivesUnschedule,
} from "./moveImpact";

const intl = createIntl({ locale: "en", messages: en });

const row = (
  id: string,
  status: string,
  publishedPartCount = 0,
  socialConnectionPlatform = "x",
) => ({ id, status, publishedPartCount, socialConnectionPlatform });

describe("survivesUnschedule", () => {
  it("keeps published, publishing, and rows holding live thread parts", () => {
    expect(survivesUnschedule(row("a", "published"))).toBe(true);
    expect(survivesUnschedule(row("b", "publishing"))).toBe(true);
    expect(survivesUnschedule(row("c", "failed", 2))).toBe(true);
  });

  it("keeps a superseded row: the server keeps it as history and archives the post", () => {
    expect(survivesUnschedule(row("s", "superseded"))).toBe(true);
    expect(moveToDraftsImpact([row("s", "superseded"), row("p", "pending")]))
      .toMatchObject({ stops: ["x"], published: true, dropsFailed: false });
  });

  it("drops everything else", () => {
    for (const status of ["pending", "reminded", "failed", "cancelled", "skipped"]) {
      expect(survivesUnschedule(row("x", status))).toBe(false);
    }
  });
});

describe("moveToDraftsImpact", () => {
  it("returns a post of settled rows only to Drafts without asking", () => {
    const impact = moveToDraftsImpact([row("me", "cancelled"), row("a", "skipped")]);
    expect(impact).toMatchObject({ stops: [], published: false, publishing: false });
    expect(moveIsSilent(impact)).toBe(true);
    expect(moveImpactAction(impact, intl)).toBe("Move to Drafts");
  });

  // A group card on X, Threads and Bluesky said "2 other
  // deliveries of this post will be cancelled" — counted from an arbitrary row.
  it("names every channel it stops, read from the whole post, and always asks", () => {
    const impact = moveToDraftsImpact([
      row("a", "pending", 0, "x"),
      row("b", "pending", 0, "threads"),
      row("c", "reminded", 0, "bluesky"),
      // Already settled: dropping it changes nothing the user cares about.
      row("d", "skipped", 0, "linkedin"),
    ]);
    expect(impact.stops).toEqual(["x", "threads", "bluesky"]);
    expect(moveIsSilent(impact)).toBe(false);
    expect(moveImpactTitle(impact, intl)).toBe("Cancel this post's schedule?");
    expect(moveImpactBody(impact, intl)).toBe(
      "It won't go out on X, Threads, and Bluesky. The post moves to Drafts with everything kept, so you can schedule it again.",
    );
    expect(moveImpactAction(impact, intl)).toBe("Cancel schedule");
  });

  it("asks for a single channel too, and names it once per network", () => {
    const one = moveToDraftsImpact([row("a", "pending", 0, "x")]);
    expect(moveIsSilent(one)).toBe(false);
    expect(moveImpactBody(one, intl)).toMatch(/^It won't go out on X\. /);
    const two = moveToDraftsImpact([row("a", "pending", 0, "x"), row("b", "pending", 0, "x")]);
    expect(moveImpactBody(two, intl)).toMatch(/^It won't go out on X\. /);
  });

  // The reviewer's case 1: a mid-flight sibling is KEPT by the server, so the
  // post stays scheduled and still publishes — the old dialog counted it as
  // "will be cancelled" and promised Drafts.
  it("reports a publishing sibling as kept, not cancelled", () => {
    const impact = moveToDraftsImpact([row("me", "cancelled"), row("a", "publishing")]);
    expect(impact).toMatchObject({ stops: [], published: false, publishing: true });
    expect(moveIsSilent(impact)).toBe(false);
    expect(moveImpactTitle(impact, intl)).toBe("A delivery is publishing right now");
    expect(moveImpactBody(impact, intl)).toBe("It stays scheduled and still goes out on that channel.");
    expect(moveImpactAction(impact, intl)).toBe("Drop the rest");
  });

  it("cancels the rest while one channel is publishing, and says the post stays scheduled", () => {
    const impact = moveToDraftsImpact([row("a", "pending", 0, "threads"), row("b", "publishing", 0, "x")]);
    expect(moveImpactTitle(impact, intl)).toBe("Part of this post is publishing now");
    expect(moveImpactBody(impact, intl)).toBe(
      "It won't go out on Threads. The delivery already publishing can't be stopped, so the post stays scheduled.",
    );
    expect(moveImpactAction(impact, intl)).toBe("Cancel schedule");
  });

  // The reviewer's case 2: a failed sibling with live thread parts is kept too,
  // and archives the post.
  it("treats a failed sibling with live parts as history, not a cancellation", () => {
    const impact = moveToDraftsImpact([row("me", "cancelled"), row("a", "failed", 1)]);
    expect(impact).toMatchObject({ stops: [], published: true, publishing: false });
    expect(moveImpactTitle(impact, intl)).toBe("This post already went out");
    expect(moveImpactBody(impact, intl)).toBe(
      "Part of it already published, so the post goes to Archive instead of Drafts.",
    );
    expect(moveImpactAction(impact, intl)).toBe("Move to Archive");
  });

  it("says both halves when a pending channel and a published one exist", () => {
    const impact = moveToDraftsImpact([row("me", "skipped"), row("a", "pending", 0, "bluesky"), row("b", "published")]);
    expect(impact).toMatchObject({ stops: ["bluesky"], published: true, publishing: false });
    expect(moveImpactTitle(impact, intl)).toBe("Part of this post already went out");
    expect(moveImpactBody(impact, intl)).toBe(
      "It won't go out on Bluesky. The post moves to Archive, since part of it is already live.",
    );
    expect(moveImpactAction(impact, intl)).toBe("Cancel schedule");
  });

  it("lets mid-flight win over history — the post stays scheduled", () => {
    const impact = moveToDraftsImpact([row("me", "cancelled"), row("a", "published"), row("b", "publishing")]);
    expect(impact).toMatchObject({ published: true, publishing: true });
    expect(moveImpactTitle(impact, intl)).toBe("A delivery is publishing right now");
    expect(moveImpactAction(impact, intl)).toBe("Drop the rest");
  });

  it("asks before dropping a failed delivery, though nothing goes out", () => {
    const impact = moveToDraftsImpact([row("me", "cancelled"), row("a", "failed")]);
    expect(impact).toMatchObject({ stops: [], dropsFailed: true });
    expect(moveIsSilent(impact)).toBe(false);
    expect(moveImpactTitle(impact, intl)).toBe("Move the whole post to Drafts?");
    expect(moveImpactAction(impact, intl)).toBe("Move to Drafts");
  });

  it("warns without names when the rows could not be read", () => {
    const impact = { stops: [], dropsFailed: false, published: false, publishing: false, unknown: true };
    expect(moveIsSilent(impact)).toBe(false);
    expect(moveImpactTitle(impact, intl)).toBe("Cancel this post's schedule?");
    expect(moveImpactBody(impact, intl)).toBe("This drops every queued delivery of this post, on every channel.");
    expect(moveImpactAction(impact, intl)).toBe("Cancel schedule");
  });
});
