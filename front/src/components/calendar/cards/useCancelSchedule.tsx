"use client";

import { useRef, useState, type MouseEvent } from "react";
import { useIntl, type IntlShape } from "react-intl";
import { toast } from "sonner";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent,
  AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog";
import { apiErrorText } from "@/lib/apiErrorText";
import { unschedulePost } from "@/services/posts";
import { listPostRows } from "@/services/scheduled-posts";
import type { Post } from "@/types/post";
import { isChanged, sayChanged } from "../move/useCalendarMove";
import {
  cancelsSchedule, moveImpactAction, moveImpactBody, moveImpactTitle, moveIsSilent, moveToDraftsImpact,
  survivesUnschedule, type MoveImpact,
} from "./moveImpact";

/** What the server actually did, in the user's words. */
function cancelResultToast(status: string, cancelled: boolean, intl: IntlShape): string {
  if (status === "archived") {
    return intl.formatMessage({
      id: "calendar.post_actions.moved_to_archive_partly_out",
      defaultMessage: "Moved to Archive — part of it already went out",
    });
  }
  if (status === "scheduled") {
    return intl.formatMessage({
      id: "calendar.post_actions.kept_scheduled_publishing",
      defaultMessage: "Kept scheduled — a delivery is publishing right now",
    });
  }
  return cancelled
    ? intl.formatMessage({ id: "calendar.post_actions.schedule_cancelled_to_drafts", defaultMessage: "Schedule cancelled — moved to Drafts" })
    : intl.formatMessage({ id: "calendar.post_actions.moved_to_drafts", defaultMessage: "Moved to Drafts" });
}

/**
 * "Cancel schedule" on a whole post — the calendar card's menu and peek, and
 * the composer — one act: read every delivery of the post, say what stops and
 * where the post lands (`moveImpact`, the server's own rule), then
 * `unschedulePost` with the rows that read showed, so a delivery scheduled or
 * claimed meanwhile is never dropped unseen (409 `delivery_changed`).
 * A post with nothing going out (only cancelled or skipped rows) returns to
 * Drafts without asking; anything still going out always asks first.
 */
export function useCancelSchedule({
  postId,
  onDone,
  onStale,
}: {
  postId: string | null | undefined;
  /** The server's answer: the post as it now is (draft, archived, or kept scheduled). */
  onDone: (post: Post) => void;
  /** The post changed since the read: the caller refreshes. */
  onStale?: () => void;
}) {
  const intl = useIntl();
  const [impact, setImpact] = useState<MoveImpact | null>(null);
  const [busy, setBusy] = useState(false);
  // The rows the read showed dropping: the server refuses any other set.
  // Unset when unread.
  const dropIdsRef = useRef<string[] | undefined>(undefined);
  const impactRef = useRef<MoveImpact | null>(null);

  const confirm = async () => {
    if (busy || !postId) return;
    setBusy(true);
    try {
      const post = await unschedulePost(postId, dropIdsRef.current);
      toast.success(cancelResultToast(post.status, !!impactRef.current && cancelsSchedule(impactRef.current), intl));
      setImpact(null);
      onDone(post);
    } catch (err) {
      setImpact(null);
      if (isChanged(err)) {
        sayChanged(intl);
        onStale?.();
        return;
      }
      toast.error(intl.formatMessage({ id: "calendar.post_actions.cancel_failed", defaultMessage: "Couldn't cancel schedule" }), {
        description: apiErrorText(err, intl),
      });
    } finally {
      setBusy(false);
    }
  };

  const start = async (e?: MouseEvent) => {
    e?.stopPropagation();
    if (busy || !postId) return;
    setBusy(true);
    let read: MoveImpact;
    try {
      const rows = await listPostRows(postId);
      read = moveToDraftsImpact(rows);
      dropIdsRef.current = rows.filter((row) => !survivesUnschedule(row)).map((row) => row.id);
    } catch {
      // The rows could not be read — ask anyway rather than acting blind.
      dropIdsRef.current = undefined;
      read = { stops: [], dropsFailed: false, published: false, publishing: false, unknown: true };
    }
    impactRef.current = read;
    setBusy(false);
    if (moveIsSilent(read)) {
      void confirm();
      return;
    }
    setImpact(read);
  };

  return { impact, busy, start, confirm, close: () => setImpact(null) };
}

export type CancelScheduleState = ReturnType<typeof useCancelSchedule>;

/** The confirm "Cancel schedule" opens: what stops, where the post lands. */
export function CancelScheduleDialog({ cancel, note }: { cancel: CancelScheduleState; note?: string | null }) {
  const intl = useIntl();
  const { impact, busy, confirm, close } = cancel;
  const cancels = !!impact && cancelsSchedule(impact);
  return (
    <AlertDialog
      open={impact !== null}
      onOpenChange={(next) => {
        if (!busy && !next) close();
      }}
    >
      {/* Portaled, yet React bubbles its events to the card: keep a click here from opening the composer. */}
      <AlertDialogContent data-testid="cancel-schedule-dialog" onClick={(e) => e.stopPropagation()}>
        <AlertDialogHeader>
          <AlertDialogTitle>{impact ? moveImpactTitle(impact, intl) : ""}</AlertDialogTitle>
          <AlertDialogDescription>
            {impact ? moveImpactBody(impact, intl) : ""}
            {note ? ` ${note}` : ""}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel disabled={busy}>
            {cancels
              ? intl.formatMessage({ id: "calendar.post_actions.keep_scheduled", defaultMessage: "Keep scheduled" })
              : intl.formatMessage({ id: "calendar.post_actions.keep_it", defaultMessage: "Keep it" })}
          </AlertDialogCancel>
          <AlertDialogAction
            disabled={busy}
            data-testid="cancel-schedule-confirm"
            onClick={(e) => {
              e.preventDefault();
              void confirm();
            }}
          >
            {impact ? moveImpactAction(impact, intl) : ""}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
