"use client";

import { useRef, type ReactNode } from "react";
import { CalendarClock, ChevronDown, FileText, Send } from "lucide-react";
import { useIntl } from "react-intl";

import { Button } from "@/components/ui/button";
import { useAccessState } from "@/hooks/useAccessState";
import { Hint } from "@/components/ui/tooltip";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";

export interface QueueSplitButtonProps {
  disabled?: boolean;
  /** Why it is disabled, shown on hover (a turn still running: "Available when the agent finishes"). */
  disabledReason?: string | null;
  /** The main half: the next free slot of every selected account. */
  onQueue?: () => void;
  onPickTime?: () => void;
  /** Opens the publish confirmation (preview, price, button); never publishes by itself. */
  onPublishNow?: () => void;
  /** Save as draft (queued: Move to Drafts); none hides it — the post already is a draft. */
  onSaveDraft?: () => void;
  /** Its words where the caller knows better (a list card still going out: "Cancel schedule"). */
  saveDraftLabel?: string;
  /** Its icon to match the card's "⋯" row for the same move. */
  saveDraftIcon?: ReactNode;
  /** Already queued: "Reschedule" picks a new time; the menu publishes now or takes it back to drafts. */
  queued?: boolean;
  /** A channel of the post has its posting slots off: no Queue — the
   *  main half is Schedule (picks a time) and the menu keeps Publish now. */
  slotsOff?: boolean;
  /** The slot Queue takes, shown before the click ("Queue · Tue 9:30"); none while read,
   *  or when the accounts' next slots differ. */
  queueTime?: string | null;
  /** Where each account's next slot is, on hover of the main half. */
  queueHint?: string | null;
}

/**
 * The post's one placing control, shared by the Studio card, the composer and
 * the calendar: "Queue · Tue 9:30" puts it in the next free slot; the arrow offers a picked
 * time, publish now and save as draft. With a channel's posting slots off the
 * main half is "Schedule" (a picked time) instead.
 */
export function QueueSplitButton({
  disabled, disabledReason, onQueue: queue, onPickTime: pickTime, onPublishNow: publishNow, onSaveDraft, saveDraftLabel, saveDraftIcon, queued, slotsOff, queueTime, queueHint,
}: QueueSplitButtonProps) {
  const { formatMessage } = useIntl();
  // A view-mode account places nothing: every way to do it opens the plans instead.
  const { planFirst } = useAccessState();
  const afterPlan = (act?: () => void) => act && (() => { if (!planFirst()) act(); });
  const [onQueue, onPickTime, onPublishNow] = [afterPlan(queue), afterPlan(pickTime), afterPlan(publishNow)];
  // Pick a time… opens the composer on its date picker: it runs once this menu has closed,
  // and the menu does not take the focus back — that shut the picker as it opened.
  const afterCloseRef = useRef<(() => void) | null>(null);
  const queueing = !queued && !slotsOff;
  return (
    <Hint content={disabled ? disabledReason : queueing ? queueHint : null}>
      <div className="inline-flex items-stretch gap-px">
        <Button
          variant="accent"
          size="sm"
          disabled={disabled}
          onClick={queued || slotsOff ? onPickTime : onQueue}
          data-testid="queue-main"
          className="rounded-none rounded-l-lg pr-3 pointer-coarse:h-11"
        >
          <CalendarClock className="size-3.5" />
          {queued
            ? formatMessage({ id: "studio.work.reschedule", defaultMessage: "Reschedule" })
            : slotsOff
              ? formatMessage({ id: "studio.work.schedule", defaultMessage: "Schedule" })
              : queueTime
                ? formatMessage({ id: "studio.work.queue_at", defaultMessage: "Queue · {time}" }, { time: queueTime })
                : formatMessage({ id: "studio.work.queue", defaultMessage: "Queue" })}
        </Button>
        <DropdownMenu>
          <DropdownMenuTrigger asChild disabled={disabled}>
            <Button
              variant="accent"
              size="sm"
              aria-label={formatMessage({ id: "studio.work.queue_more", defaultMessage: "More ways to place this post" })}
              className="rounded-none rounded-r-lg px-2 has-[>svg]:px-2 pointer-coarse:h-11 pointer-coarse:min-w-11"
            >
              <ChevronDown className="size-3.5" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent
            align="end"
            className="w-56"
            onCloseAutoFocus={(e) => {
              const action = afterCloseRef.current;
              afterCloseRef.current = null;
              if (!action) return;
              e.preventDefault();
              action();
            }}
          >
            {/* Slots off, or already placed: the main half already picks the time. */}
            {!queued && !slotsOff && (
              <DropdownMenuItem onSelect={() => { afterCloseRef.current = onPickTime ?? null; }}>
                <CalendarClock className="size-4" />
                {formatMessage({ id: "studio.work.pick_time", defaultMessage: "Pick a time…" })}
              </DropdownMenuItem>
            )}
            {(!queued || onPublishNow) && (
              <DropdownMenuItem onSelect={onPublishNow}>
                <Send className="size-4" />
                {formatMessage({ id: "studio.work.publish_now", defaultMessage: "Publish now…" })}
              </DropdownMenuItem>
            )}
            {/* None: it already is a draft, so "Save as draft" would do nothing. */}
            {onSaveDraft && (
              <>
                <DropdownMenuSeparator />
                <DropdownMenuItem onSelect={onSaveDraft}>
                  {saveDraftIcon ?? <FileText className="size-4" />}
                  {saveDraftLabel ?? (queued
                    ? formatMessage({ id: "calendar.post_actions.move_to_drafts", defaultMessage: "Move to Drafts" })
                    : formatMessage({ id: "studio.work.save_draft", defaultMessage: "Save as draft" }))}
                </DropdownMenuItem>
              </>
            )}
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    </Hint>
  );
}
