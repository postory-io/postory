import { createIntl } from "react-intl";
import { expect, it } from "vitest";
import { nextPartLabel, soonestPart } from "./nextPart";

const intl = createIntl({ locale: "en", messages: {}, onError: () => {} });
const now = new Date(2026, 11, 16, 19, 0, 0);
const at = (minutes: number) => new Date(now.getTime() + minutes * 60_000).toISOString();

it("counts down under an hour, names the time past it, and says when the part is due", () => {
  expect(nextPartLabel(at(4.2), now, intl)).toBe("next part in 5 min");
  expect(nextPartLabel(at(90), now, intl)).toMatch(/^next part at 8:30/);
  expect(nextPartLabel(at(60 * 24), now, intl)).toMatch(/^next part at Dec 17/);
  expect(nextPartLabel(at(0), now, intl)).toBe("sending the next part");
});

it("names a comment added to a live post as one", () => {
  expect(nextPartLabel(at(29), now, intl, true)).toBe("comment in 29 min");
  expect(nextPartLabel(at(90), now, intl, true)).toMatch(/^comment at 8:30/);
  expect(nextPartLabel(at(0), now, intl, true)).toBe("sending the comment");
});

it("picks the account whose next part goes first", () => {
  const first = { published: 1, parts: 2, at: at(5) };
  expect(soonestPart([undefined, { published: 1, parts: 3, at: at(9) }, first, null])).toBe(first);
  expect(soonestPart([null])).toBeUndefined();
});
