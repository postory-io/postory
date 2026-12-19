"use client";

import { useCallback, useEffect, useRef } from "react";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import { isDrafting } from "@/components/feeds/feedText";
import { getFeed, type Feed } from "@/services/feeds";
import { notifyCreditsSpent } from "@/services/usage";

/** How often, and how many times at most, a feed is re-read while its drafts are written. */
export const FOLLOW_INTERVAL_MS = 3000;
export const FOLLOW_MAX_READS = 40;
/**
 * Reads after every Check now, whatever its answer: the drafting it enqueues
 * may pause the user's feeds for credits a moment after the answer was built,
 * and the cards must show that pause without a reload.
 */
export const AFTER_CHECK_READS = 1;

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

const changed = (a: Feed, b: Feed) =>
  a.waiting_count !== b.waiting_count ||
  a.drafted_count !== b.drafted_count ||
  a.status !== b.status ||
  a.wait_reason !== b.wait_reason ||
  a.wait_until !== b.wait_until;

/**
 * After Check now or Turn on, the worker writes the feed's drafts. This re-reads
 * the feed (`GET /api/feeds/{id}`) every few seconds while its items are being
 * written — bounded by {@link FOLLOW_MAX_READS} — and hands each changed row to
 * `onFeed` (the card and its Items). When it stops, the sidebar balance is
 * refetched if anything was written, and a toast says how many drafts are ready.
 * `minReads` reads at least that many times (a check the worker runs first).
 */
export function useFeedDrafting(onFeed: (feed: Feed) => void) {
  const intl = useIntl();
  const alive = useRef(true);
  const following = useRef(new Set<string>());

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  return useCallback(
    async (start: Feed, { minReads = 0 }: { minReads?: number } = {}) => {
      if (following.current.has(start.id)) return;
      following.current.add(start.id);
      let latest = start;
      try {
        for (let read = 0; read < FOLLOW_MAX_READS; read += 1) {
          if (read >= minReads && !isDrafting(latest)) break;
          await sleep(FOLLOW_INTERVAL_MS);
          if (!alive.current) return;
          const next = await getFeed(start.id);
          if (!alive.current) return;
          if (changed(latest, next)) onFeed(next);
          latest = next;
        }
      } catch (error) {
        // A failed read leaves the card as the last answer showed it.
        console.error("Could not re-read the feed", error);
      } finally {
        following.current.delete(start.id);
      }
      if (!alive.current) return;
      const made = latest.drafted_count - start.drafted_count;
      if (made > 0 || latest.waiting_count < start.waiting_count) notifyCreditsSpent();
      if (made > 0) {
        toast.success(
          intl.formatMessage(
            {
              id: "feeds.drafts_ready",
              defaultMessage: "{count, plural, one {# draft is ready} other {# drafts are ready}} in Drafts.",
            },
            { count: made }
          )
        );
      }
    },
    [intl, onFeed]
  );
}
