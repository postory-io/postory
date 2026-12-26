// front/src/app/[lang]/(protected)/calendar/_lib/useCalendarFocus.ts
"use client";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { useIntl } from "react-intl";
import { toast } from "sonner";
import { format } from "date-fns";

import { getPost } from "@/services/posts";
import { listPostRows } from "@/services/scheduled-posts";
import { ApiError } from "@/services/api";
import { calendarFocusTarget, focusRunGuard } from "@/components/post/postFocusResolution";
import type { CalendarStatusFilter } from "@/components/calendar/statusFilter";
import type { ScheduledPost } from "@/types/scheduled-post";

/** How long the board waits for the focused card to paint (the banners' hold, a slow read). */
const FIND_CAP_MS = 10_000;
/** How long the card blinks (`animate-glow-focus`). */
const BLINK_MS = 3_000;

interface Input {
  statusFilter: CalendarStatusFilter;
  setStatusFilter: (s: CalendarStatusFilter) => void;
  filterConnectionId: string | null;
  handleSelectConnector: (id: string | null) => void;
  labelIds: string[];
  setLabelIds: (ids: string[]) => void;
  setCurrentDate: (d: Date) => void;
}

/**
 * The calendar's half of the page's one `?focus=<post id>` link (the list's
 * is `list/useDraftDeepLinks`): the open view (Day, Week, Month) steps to the
 * post's day — a draft's at its event date, where the grid draws it — drops a
 * status, channel or tag filter that would hide it, opens a full cell's "+N
 * more" that holds it, scrolls its card into view and blinks it, then takes
 * `focus` off the address — kept there, with a Retry, while the post can't be read. Returns the post to blink.
 */
export function useCalendarFocus(input: Input): string | null {
  const intl = useIntl();
  const focusParam = useSearchParams().get("focus");
  const [focusedPostId, setFocusedPostId] = useState<string | null>(null);
  const handledRef = useRef<string | null>(null);
  // A Retry after a failed read runs the same link again.
  const [attempt, setAttempt] = useState(0);
  const blinkRef = useRef<number | null>(null);
  // The run reads the filters as they are when the post's answer lands.
  const latest = useRef(input);
  useLayoutEffect(() => {
    latest.current = input;
  });

  useEffect(() => () => { if (blinkRef.current) window.clearTimeout(blinkRef.current); }, []);

  useEffect(() => {
    // A second link to the same post must focus again: forget it once the param is gone.
    if (!focusParam) {
      handledRef.current = null;
      return;
    }
    if (handledRef.current === focusParam) return;
    handledRef.current = focusParam;
    const id = focusParam;
    let cancelled = false;
    let poll: number | undefined;
    // A cleanup before the run ends (a strict-mode remount) lets the rerun take it up.
    const run = focusRunGuard(handledRef, id);
    const done = () => {
      run.settle();
      stripFocusParam();
    };

    void (async () => {
      let target;
      try {
        const post = await getPost(id);
        const rows: ScheduledPost[] = post.status === "draft" ? [] : await listPostRows(id);
        if (cancelled) return;
        const { statusFilter, setStatusFilter, filterConnectionId, handleSelectConnector, labelIds, setLabelIds, setCurrentDate } = latest.current;
        target = calendarFocusTarget(post, rows, filterConnectionId);
        if (statusFilter !== "all" && statusFilter !== target.status) setStatusFilter("all");
        if (filterConnectionId && !target.connectionIds.includes(filterConnectionId)) {
          handleSelectConnector(null);
          toast(intl.formatMessage({ id: "drafts.focus.all_accounts", defaultMessage: "Showing all channels" }));
        }
        if (labelIds.length && !post.labels?.some((l) => labelIds.includes(l.id))) setLabelIds([]);
        setCurrentDate(target.at);
      } catch (err) {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 404) {
          toast.error(intl.formatMessage({ id: "drafts.focus.not_found", defaultMessage: "That post no longer exists" }));
          done();
          return;
        }
        // Any other failure keeps the link in the address: Retry reads it again.
        run.settle();
        toast.error(intl.formatMessage({ id: "calendar.focus.load_failed", defaultMessage: "Couldn't open that post" }), {
          // Long enough to reach for its Retry; a reload reads the kept link too.
          duration: 10_000,
          // Closed with no Retry: the link goes, so a second click on it is a new one.
          onAutoClose: () => stripFocusParam(id),
          onDismiss: () => stripFocusParam(id),
          action: {
            label: intl.formatMessage({ id: "calendar.load_error.retry", defaultMessage: "Retry" }),
            onClick: () => {
              handledRef.current = null;
              setAttempt((n) => n + 1);
            },
          },
        });
        return;
      }

      // The card paints once its window is read: wait for it on its own day, then
      // scroll a frame after the view's own opening position (`CalendarViews`).
      const day = format(target.at, "yyyy-MM-dd");
      const card = `[data-card-post-id="${CSS.escape(id)}"][data-date="${day}"]`;
      // A full cell shows "+N more" in place of the rest: its popover holds the card.
      const more = `[data-calendar-grid] [data-testid=calendar-more-posts][data-date="${day}"][data-post-ids~="${CSS.escape(id)}"]`;
      const started = Date.now();
      let openedMore = false;
      const find = () => {
        if (cancelled) return;
        const inGrid = document.querySelector<HTMLElement>(`[data-calendar-grid] ${card}`);
        const found = inGrid ?? document.querySelector<HTMLElement>(`[data-testid=calendar-more-posts-popover] ${card}`);
        if (!found) {
          const trigger = openedMore ? null : document.querySelector<HTMLElement>(more);
          if (trigger) {
            openedMore = true;
            // Into view first: the popover opens beside its trigger, never below the fold.
            trigger.scrollIntoView({ block: "center", inline: "center" });
            requestAnimationFrame(() => { if (!cancelled) trigger.click(); });
          }
          // Never drawn: the view stays on its day.
          if (Date.now() - started > FIND_CAP_MS) done();
          else poll = window.setTimeout(find, 100);
          return;
        }
        requestAnimationFrame(() => requestAnimationFrame(() => {
          if (cancelled) return;
          // In the popover, only its own list scrolls: the page stays under it.
          found.scrollIntoView(inGrid ? { behavior: "smooth", block: "center", inline: "center" } : { block: "nearest", inline: "nearest" });
          setFocusedPostId(id);
          if (blinkRef.current) window.clearTimeout(blinkRef.current);
          blinkRef.current = window.setTimeout(() => setFocusedPostId(null), BLINK_MS);
          done();
        }));
      };
      find();
    })();

    return () => {
      cancelled = true;
      if (poll) window.clearTimeout(poll);
      run.release();
    };
  }, [focusParam, intl, attempt]);

  return focusedPostId;
}

/** Take `focus` off the address (replace, every other param kept), as the list does; with `id`, only that post's. */
export function stripFocusParam(id?: string) {
  const sp = new URLSearchParams(window.location.search);
  if (!sp.has("focus") || (id && sp.get("focus") !== id)) return;
  sp.delete("focus");
  const query = sp.toString();
  window.history.replaceState(null, "", `${window.location.pathname}${query ? `?${query}` : ""}`);
}
