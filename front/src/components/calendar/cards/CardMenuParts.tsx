"use client";
import { Link2, MessageSquare } from "lucide-react";
import { useIntl } from "react-intl";

import { useCopyPostLink } from "@/components/post/open-in-chat/useCopyPostLink";
import { Hint } from "@/components/ui/tooltip";
import { PlatformAvatar } from "@/components/ui/platform-avatar";
import { rowsOf } from "@/lib/calendarGroups";
import { openPostInChat } from "@/lib/openPostInChat";
import { atHandle } from "@/lib/platformNames";
import type { CalendarPostItem } from "@/types/calendar";
import { CardStatusBadge } from "./CardStatusBadge";

/** The card's post can still change, so a chat can work on it: a draft, or a delivery not out yet (a failed one too). */
export function canOpenInChat(item: CalendarPostItem): boolean {
  if (item.postStatus) return item.postStatus === "draft";
  return rowsOf(item).some((r) => ["pending", "reminded", "failed", "cancelled", "skipped"].includes(r.status));
}

/** A group card's accounts with each one's status, at the top of its menu. */
export function CardMenuAccounts({ rows }: { rows: CalendarPostItem[] }) {
  return (
    <ul data-testid="card-menu-accounts" className="mb-1 flex flex-col gap-1 border-b border-line2 px-2 pb-1.5 pt-0.5">
      {rows.map((r) => (
        <li key={r.id} className="flex min-w-0 items-center gap-1.5 text-xs text-dim">
          <PlatformAvatar
            platform={r.socialConnectionPlatform}
            avatarUrl={r.socialConnectionAvatarUrl}
            username={r.socialConnectionUsername}
            displayName={r.socialConnectionDisplayName}
            size={16}
          />
          <span className="ltr-run min-w-0 flex-1 truncate">
            {atHandle(r.socialConnectionUsername, r.socialConnectionPlatform, r.socialConnectionDisplayName)}
          </span>
          <CardStatusBadge item={r} isDraft={false} overdue={false} className="shrink-0" />
        </li>
      ))}
    </ul>
  );
}

const ROW = "flex w-full items-center gap-2 px-2 py-1.5 text-left text-sm text-foreground hover:bg-muted pointer-coarse:min-h-11";

/** Open in chat and Copy link, as the menu's rows or (`rowClassName`) the peek's buttons. An archived post has neither. */
export function CardPostLinks({ item, source, onDone, rowClassName = ROW, testIdPrefix = "card-menu" }: {
  item: CalendarPostItem;
  source: "calendar_menu" | "calendar_peek";
  onDone?: () => void;
  rowClassName?: string;
  testIdPrefix?: string;
}) {
  const { formatMessage } = useIntl();
  const link = useCopyPostLink();
  if (item.postStatus === "archived") return null;
  return (
    <>
      {canOpenInChat(item) && (
        <button type="button" data-testid={`${testIdPrefix}-open-in-chat`} className={rowClassName} onClick={() => {
          onDone?.();
          openPostInChat({ postId: item.postId, source });
        }}>
          <MessageSquare className="size-3.5" />
          <span className="min-w-0 truncate">{formatMessage({ id: "posts.open_in_chat.title", defaultMessage: "Open in chat" })}</span>
        </button>
      )}
      <Hint content={link.hint} side="left">
        <button type="button" data-testid={`${testIdPrefix}-copy-link`} className={rowClassName} onClick={() => {
          onDone?.();
          void link.copy(item.postId);
        }}>
          <Link2 className="size-3.5" />
          <span className="min-w-0 truncate">{link.label}</span>
        </button>
      </Hint>
    </>
  );
}
