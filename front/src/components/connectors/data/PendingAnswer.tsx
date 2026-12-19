"use client";

import { useState } from "react";
import { CornerDownRight, Loader2 } from "lucide-react";
import { useIntl, type IntlShape } from "react-intl";
import { toast } from "sonner";

import { ViaAiAppChip } from "@/components/post/ViaAiAppChip";
import { isAgentWrite } from "@/lib/provenance";
import { Button } from "@/components/ui/button";
import { updatePostStatus } from "@/services/posts";
import type { AccountDataReceivedReply } from "@/types/accountData";

import { answerDisplayText } from "./receivedReplyText";

type Pending = NonNullable<AccountDataReceivedReply["pending_answer"]>;

/** "14:05" today, "Sep 22, 14:05" this year, "Jan 15, 2027, 14:05" beyond it. */
function sendTime(intl: IntlShape, iso: string): string {
  const when = new Date(iso);
  const now = new Date();
  if (when.toDateString() === now.toDateString()) {
    return intl.formatTime(when, { hour: "2-digit", minute: "2-digit" });
  }
  return intl.formatDate(when, {
    month: "short",
    day: "numeric",
    ...(when.getFullYear() !== now.getFullYear() && { year: "numeric" }),
    hour: "2-digit",
    minute: "2-digit",
  });
}

function stateLine(intl: IntlShape, answer: Pending): string {
  if (answer.failed) {
    return intl.formatMessage({ id: "connectors.pending_answer.failed", defaultMessage: "Couldn't send" });
  }
  if (answer.status === "scheduled") {
    return answer.scheduled_at
      ? intl.formatMessage(
          { id: "connectors.pending_answer.sends_at", defaultMessage: "Sends at {time}" },
          { time: sendTime(intl, answer.scheduled_at) },
        )
      : intl.formatMessage({ id: "connectors.pending_answer.queued", defaultMessage: "Queued answer" });
  }
  return intl.formatMessage({ id: "connectors.pending_answer.draft", defaultMessage: "Draft answer" });
}

/**
 * The answer a received reply is still waiting on — a draft, or a reply queued
 * to send (`back/app/services/x_data/pending_answers.py`). Replies are not
 * content to plan, so the Drafts tabs and calendar leave them out and this is
 * where one is seen and dropped. Once sent, the archive's "Your answer" block
 * takes over.
 *
 * Discard is the ordinary archive (`PATCH /api/posts/{id}/status`): it cancels
 * any live schedule row and refuses a reply that is mid-publish. The block
 * hides on success; the next read shows any older answer behind it.
 */
export function PendingAnswer({
  answer,
  repliedTo,
}: {
  answer: Pending;
  repliedTo: string | null;
}) {
  const intl = useIntl();
  const [busy, setBusy] = useState(false);
  const [gone, setGone] = useState(false);
  if (gone) return null;
  const text = answerDisplayText(answer.text, repliedTo);

  const discard = async () => {
    setBusy(true);
    try {
      await updatePostStatus(answer.post_id, "archived");
      setGone(true);
      toast.success(intl.formatMessage({ id: "connectors.pending_answer.discarded", defaultMessage: "Answer discarded" }));
    } catch (error) {
      console.error("Could not discard the pending answer", error);
      toast.error(
        intl.formatMessage({
          id: "connectors.pending_answer.discard_failed",
          defaultMessage: "Couldn't discard that answer. If it is sending right now, wait a moment.",
        }),
      );
      setBusy(false);
    }
  };

  return (
    <div
      data-testid="received-reply-pending-answer"
      data-status={answer.failed ? "failed" : answer.status}
      className="mt-2 rounded-lg border border-dashed border-spot-text/40 bg-accent/[0.06] px-2.5 py-2 sm:flex sm:gap-2 sm:px-3"
    >
      <CornerDownRight
        className="mt-0.5 hidden size-3.5 shrink-0 text-muted-foreground sm:block"
        aria-hidden
      />
      <div className="min-w-0 flex-1">
        <div className="flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground">
          <span className={answer.failed ? "font-medium text-block-text" : "font-medium text-foreground"}>
            {stateLine(intl, answer)}
          </span>
          {isAgentWrite(answer.created_via) && (
            <span className="flex shrink-0">
              <ViaAiAppChip createdVia={answer.created_via} clientKind={answer.mcp_client_kind} clientLabel={answer.mcp_client_label} />
            </span>
          )}
          <Button
            type="button"
            variant="ghost"
            size="sm"
            disabled={busy}
            onClick={() => void discard()}
            data-testid="received-reply-pending-discard"
            className="ml-auto h-6 shrink-0 px-2 text-xs"
          >
            {busy && <Loader2 className="mr-1 size-3 animate-spin" aria-hidden />}
            {intl.formatMessage({ id: "connectors.pending_answer.discard", defaultMessage: "Discard" })}
          </Button>
        </div>
        {text && (
          <p className="mt-0.5 line-clamp-4 whitespace-pre-wrap break-words text-sm">{text}</p>
        )}
      </div>
    </div>
  );
}
