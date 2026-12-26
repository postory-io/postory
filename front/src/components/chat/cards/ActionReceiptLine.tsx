"use client";

import { ArrowUpRight } from "lucide-react";
import { useIntl } from "react-intl";

import { StatusDot, type StatusTone } from "@/components/studio/chassis";
import { placementNetworks, placementWhen } from "@/components/studio/workspace/placementText";
import type { ActionReceiptKind, ActionReceiptView, StudioAccountRef } from "@/components/studio/workspace/types";
import { cn } from "@/lib/utils";

const TONE: Record<ActionReceiptKind, StatusTone> = {
  queued: "wait",
  scheduled: "wait",
  moved: "wait",
  draft_saved: "idle",
  cancelled: "idle",
  archived: "idle",
  restored: "idle",
  opened: "idle",
  deleted: "idle",
  published: "run",
  publishing: "run",
  failed: "block",
};

export interface ActionReceiptLineProps {
  receipt: ActionReceiptView;
  accounts: StudioAccountRef[];
  /** Opens the work panel at the receipt's post or plan item. */
  onOpen?: (receipt: ActionReceiptView) => void;
  onUndo?: (receipt: ActionReceiptView) => void;
}

/**
 * One line under an assistant reply that acted: "Queued · Tue 9:30 · X,
 * Bluesky · Cancel". It continues the reply's rule; the line opens the work
 * panel where the post now sits. A receipt that names its post (`preview`) is a
 * compact post card: the post's start and where it stands now, the line under it.
 */
export function ActionReceiptLine({ receipt, accounts, onOpen, onUndo }: ActionReceiptLineProps) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const action = (() => {
    switch (receipt.kind) {
      case "queued":
        return formatMessage({ id: "studio.receipt.queued", defaultMessage: "Queued" });
      case "scheduled":
        return formatMessage({ id: "studio.receipt.scheduled", defaultMessage: "Scheduled" });
      case "moved":
        return formatMessage({ id: "studio.receipt.moved", defaultMessage: "Moved" });
      case "cancelled":
        return formatMessage({ id: "studio.receipt.cancelled", defaultMessage: "Cancelled" });
      case "archived":
        return formatMessage({ id: "studio.receipt.archived", defaultMessage: "Moved to the archive" });
      case "restored":
        // Back with the publishes its archive cancelled: scheduled, not a draft; a chat
        // card never saved (no draft: no postId) comes back to the chat alone.
        if (receipt.status === "scheduled") {
          return formatMessage({ id: "studio.receipt.restored_scheduled", defaultMessage: "Restored and scheduled" });
        }
        return receipt.postId
          ? formatMessage({ id: "studio.receipt.restored", defaultMessage: "Restored to drafts" })
          : formatMessage({ id: "studio.receipt.restored_chat", defaultMessage: "Restored to this chat" });
      case "opened":
        return formatMessage({ id: "studio.receipt.opened", defaultMessage: "Opened on the board" });
      case "deleted":
        return formatMessage({ id: "studio.receipt.deleted", defaultMessage: "Deleted forever" });
      case "published":
        return formatMessage({ id: "studio.receipt.published", defaultMessage: "Published" });
      case "publishing":
        return formatMessage({ id: "studio.receipt.publishing", defaultMessage: "Publishing" });
      case "failed":
        return formatMessage({ id: "studio.receipt.failed", defaultMessage: "Didn't publish" });
      default:
        return formatMessage({ id: "studio.receipt.draft_saved", defaultMessage: "Saved to drafts" });
    }
  })();
  // Accounts settled while the others stand: "Cancelled on X" after the still-queued ones.
  const outcomes = (["cancelled", "published", "publishing", "failed"] as const).flatMap((status) => {
    const ids = (receipt.outcomes ?? []).filter((o) => o.status === status).map((o) => o.connectionId);
    if (!ids.length) return [];
    const networks = placementNetworks(ids, accounts);
    switch (status) {
      case "cancelled":
        return [formatMessage({ id: "studio.receipt.cancelled_on", defaultMessage: "Cancelled on {accounts}" }, { accounts: networks })];
      case "published":
        return [formatMessage({ id: "studio.receipt.published_on", defaultMessage: "Published on {accounts}" }, { accounts: networks })];
      case "publishing":
        return [formatMessage({ id: "studio.receipt.publishing_on", defaultMessage: "Publishing on {accounts}" }, { accounts: networks })];
      default:
        return [formatMessage({ id: "studio.receipt.failed_on", defaultMessage: "Didn't publish on {accounts}" }, { accounts: networks })];
    }
  });
  const text = [action, ...placementWhen(receipt.at, receipt.accountIds, receipt.times, accounts, intl), ...outcomes].join(" · ");
  const status = (() => {
    switch (receipt.status) {
      case "scheduled":
        return formatMessage({ id: "studio.receipt.status_scheduled", defaultMessage: "Scheduled" });
      case "archived":
        return formatMessage({ id: "studio.receipt.status_archived", defaultMessage: "In Archive" });
      case "draft":
        return formatMessage({ id: "studio.receipt.status_draft", defaultMessage: "Draft" });
      default:
        return null;
    }
  })();

  const line = (
    <div data-testid="action-receipt" className="flex w-full items-center gap-3">
      <button
        type="button"
        onClick={() => onOpen?.(receipt)}
        disabled={!onOpen}
        aria-label={formatMessage({ id: "studio.receipt.open", defaultMessage: "{action}. Show in the work panel" }, { action: text })}
        className={cn(
          "tap-target group/receipt flex min-w-0 items-center gap-2 text-left",
          onOpen && "cursor-pointer",
        )}
      >
        <span aria-hidden className="flex size-3 shrink-0 items-center justify-center">
          <StatusDot tone={TONE[receipt.kind]} pulse={receipt.kind === "publishing"} />
        </span>
        <span
          className={cn(
            "truncate text-[12.5px] transition-colors group-hover/receipt:text-ink",
            receipt.settled ? "text-faint" : "text-dim",
          )}
          suppressHydrationWarning
        >
          {text}
        </span>
        {onOpen && <ArrowUpRight className="size-3 shrink-0 text-faint transition-colors group-hover/receipt:text-spot-text" aria-hidden />}
      </button>
      {receipt.undoable && onUndo && (
        <button
          type="button"
          onClick={() => onUndo(receipt)}
          className="tap-target shrink-0 text-[11px] text-spot-text hover:underline"
        >
          {formatMessage({ id: "studio.receipt.cancel", defaultMessage: "Cancel" })}
        </button>
      )}
    </div>
  );
  if (!receipt.preview) {
    return <div className="flex w-full max-w-[88%] py-1">{line}</div>;
  }
  return (
    <div data-testid="action-post-card" className="flex w-full max-w-[88%] flex-col gap-1 py-1">
      <ReceiptPostPreview text={receipt.preview} quiet={receipt.settled} status={status} onOpen={onOpen && (() => onOpen(receipt))} />
      {line}
    </div>
  );
}

/** The compact post card a line stands under: the post's start, and where it stands when the line does not say. */
export function ReceiptPostPreview({ text, quiet = false, status, onOpen }: {
  text: string;
  quiet?: boolean;
  status?: string | null;
  onOpen?: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onOpen}
      disabled={!onOpen}
      className={cn(
        "flex w-full min-w-0 items-start gap-3 rounded-lg border border-line bg-panel px-3 py-2 text-left transition-colors",
        onOpen && "cursor-pointer hover:border-line2",
      )}
    >
      <span className={cn("line-clamp-2 min-w-0 flex-1 text-[13px] leading-snug", quiet ? "text-faint" : "text-ink")}>{text}</span>
      {status && (
        <span data-testid="action-post-status" className="shrink-0 rounded-full border border-line2 px-2 py-0.5 text-[11px] text-dim">
          {status}
        </span>
      )}
    </button>
  );
}
