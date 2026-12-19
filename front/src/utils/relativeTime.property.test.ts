/**
 * Property-based coverage for formatRelativeTime (§93.1 FE).
 *
 * The unit tests (relativeTime.test.ts) pin the 6 branch boundaries and the
 * Invalid-Date fallthrough with hand-picked examples. These properties cover the
 * ~2.6M seconds between them:
 *
 *  - TOTAL: for any valid past ISO string the result is a non-empty string and
 *    never the literal "Invalid Date" (which is what the toLocaleDateString
 *    fallthrough would emit for an unparseable input).
 *  - MONOTONE: an older timestamp is never placed in a "more recent" bucket —
 *    the bucket rank is non-decreasing in elapsed time.
 *  - DST-STABLE: the bucket depends only on the UTC-millisecond difference, so it
 *    does not jump when `now` sits just after a spring-forward and the window
 *    straddles the missing local hour.
 */
import fc from "fast-check";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { formatRelativeTime } from "./relativeTime";

// A fixed "now" so `new Date()` inside the function is deterministic across
// examples. 2025-06-15T12:00:00Z is well clear of any month/DST boundary.
const NOW = new Date("2025-06-15T12:00:00.000Z");

/**
 * Rank each bucket by how-long-ago it means. Older input must map to a rank that
 * is >= a newer input's rank; the absolute-date fallback is the oldest (5).
 */
function bucketRank(label: string): number {
  if (label === "Just now") return 0;
  if (/^\d+m ago$/.test(label)) return 1;
  if (/^\d+h ago$/.test(label)) return 2;
  if (/^\d+d ago$/.test(label)) return 3;
  if (/^\d+w ago$/.test(label)) return 4;
  return 5; // absolute "MMM D" for >= 30 days
}

const SECOND = 1000;
const DAY = 86_400 * SECOND;

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(NOW);
});
afterEach(() => {
  vi.useRealTimers();
});

describe("formatRelativeTime — properties", () => {
  it("is total: never 'Invalid Date' for any valid past ISO string", () => {
    fc.assert(
      fc.property(fc.integer({ min: 0, max: 400 * DAY }), (elapsedMs) => {
        const iso = new Date(NOW.getTime() - elapsedMs).toISOString();
        const out = formatRelativeTime(iso);
        expect(out).not.toBe("Invalid Date");
        expect(out.length).toBeGreaterThan(0);
      }),
    );
  });

  it("is monotone: an older timestamp is never in a more-recent bucket", () => {
    fc.assert(
      fc.property(
        fc.integer({ min: 0, max: 400 * DAY }),
        fc.integer({ min: 0, max: 400 * DAY }),
        (a, b) => {
          const older = Math.max(a, b);
          const newer = Math.min(a, b);
          const rankOlder = bucketRank(formatRelativeTime(new Date(NOW.getTime() - older).toISOString()));
          const rankNewer = bucketRank(formatRelativeTime(new Date(NOW.getTime() - newer).toISOString()));
          expect(rankOlder).toBeGreaterThanOrEqual(rankNewer);
        },
      ),
    );
  });

  it("bucket depends only on the ms difference, so it is stable across a DST boundary", () => {
    // US spring-forward 2025: 02:00 local jumps to 03:00 (the 02:00–03:00 hour
    // does not exist). Anchor `now` just after it and let the window straddle the
    // missing hour — a UTC-ms implementation must not shift a bucket.
    const dstNow = new Date("2025-03-09T10:30:00.000Z"); // ~05:30 EDT, post spring-forward
    vi.setSystemTime(dstNow);
    fc.assert(
      fc.property(fc.integer({ min: 0, max: 3 * DAY }), (elapsedMs) => {
        const iso = new Date(dstNow.getTime() - elapsedMs).toISOString();
        const out = formatRelativeTime(iso);
        // Same elapsed measured from a plain UTC clock with no DST notion.
        const plainNow = new Date("2020-01-15T12:00:00.000Z");
        vi.setSystemTime(plainNow);
        const plain = formatRelativeTime(new Date(plainNow.getTime() - elapsedMs).toISOString());
        vi.setSystemTime(dstNow);
        // Ranks must agree; only the absolute-date string (rank 5) legitimately
        // differs by calendar date, so compare ranks not raw strings.
        expect(bucketRank(out)).toBe(bucketRank(plain));
      }),
    );
  });
});
