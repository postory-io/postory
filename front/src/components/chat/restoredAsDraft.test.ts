import { createIntl } from "react-intl";
import { describe, expect, it } from "vitest";

import en from "@/locales/en.json";
import type { SessionDetail } from "@/types/session";

import { restoreNotice, restoreParts } from "./restoredAsDraft";

const after = (restore: SessionDetail["restore"]) => ({ restore }) as SessionDetail;
const intl = createIntl({ locale: "en", messages: en as Record<string, string> });
const notice = (restore: SessionDetail["restore"]) => restoreNotice(after(restore), intl.formatMessage);

// The notice reads what the restore did, never the card's old placement.
// Every part at once — the restore deletes the rows it could not re-arm.
describe("restoreParts", () => {
  it("returns every part a mixed restore holds", () => {
    expect(restoreParts(after({ rearmed: ["x"], passed: ["t"], refused: ["b"] }))).toEqual({ rearmed: 1, passed: 1, refused: 1 });
  });

  it("is null when it is scheduled again or had no publish", () => {
    expect(restoreParts(after({ rearmed: ["x"], passed: [], refused: [] }))).toBeNull();
    expect(restoreParts(after(null))).toBeNull();
  });
});

describe("restoreNotice", () => {
  it("says the re-armed part and the passed one, with the retry offer", () => {
    expect(notice({ rearmed: ["x"], passed: ["t"], refused: [] })).toBe(
      'Scheduled again on 1 account. Its time has passed on 1 account. Say "schedule it for …" to retry.');
  });

  it("offers the retry when nothing could be scheduled again (0 credits)", () => {
    expect(notice({ rearmed: [], passed: [], refused: ["x", "t"] })).toBe(
      'It\'s back as a draft. It couldn\'t be scheduled again on 2 accounts. Say "schedule it for …" to retry.');
  });

  it("says passed and refused together", () => {
    expect(notice({ rearmed: [], passed: ["x"], refused: ["t"] })).toBe(
      "It's back as a draft. Its time has passed on 1 account. It couldn't be scheduled again on 1 account. "
      + 'Say "schedule it for …" to retry.');
  });

  it("says nothing when every publish came back", () => {
    expect(notice({ rearmed: ["x"], passed: [], refused: [] })).toBeNull();
  });
});
