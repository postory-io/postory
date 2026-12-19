"use client";

import Link from "next/link";
import {
  Bell,
  CircleAlert,
  Download,
  Mail,
  MessageCircleReply,
  Pause,
  Plug,
  RefreshCw,
  Reply,
  Unplug,
  type LucideIcon,
} from "lucide-react";

import { BTN_INK, BTN_SM, TILE_BROKEN, TILE_WAITING } from "@/components/cards/cardStyles";
import { cn } from "@/lib/utils";
import { hasPlatformBadge, PlatformBadge } from "@/components/ui/platform-badge";

import type { AttentionItem, AttentionItemKey } from "./attentionItems";
import { trackAttentionClick } from "./homeCardClick";
import type { ResendState } from "./useAttention";
import { useDashboardIntl } from "./useDashboardIntl";

const ICON: Record<AttentionItemKey, LucideIcon> = {
  reconnect: Unplug,
  failed_posts: CircleAlert,
  email_unverified: Mail,
  connect_account: Plug,
  suspended_accounts: Pause,
  failed_replies: Reply,
  overdue_reminders: Bell,
  import_failed: Download,
  stale_style: RefreshCw,
  unanswered_comments: MessageCircleReply,
};

/**
 * The row's lead tile, in its tone. A row about one account shows that
 * platform's glyph with the problem's icon as a small corner badge; the rest
 * (the email, plan-wide counts) show the problem's icon alone.
 */
function LeadTile({ item }: { item: AttentionItem }) {
  const Icon = ICON[item.key] ?? CircleAlert;
  const tile = item.tone === "broken" ? TILE_BROKEN : TILE_WAITING;
  if (!hasPlatformBadge(item.platform)) {
    return (
      <span aria-hidden className={tile}>
        <Icon />
      </span>
    );
  }
  return (
    <span aria-hidden className={cn(tile, "relative")} data-platform={item.platform}>
      <PlatformBadge platform={item.platform} size={20} />
      <span
        className={cn(
          "absolute -bottom-1 -right-1 grid size-3.5 place-items-center rounded-full bg-card ring-2 ring-card",
          item.tone === "broken" ? "text-block-text" : "text-[color-mix(in_srgb,var(--wait)_70%,var(--ink))]",
        )}
      >
        {/* `!`: the tile's `[&_svg]:size-4` would otherwise win over a plain size. */}
        <Icon className="size-2.5! stroke-[2.25]!" />
      </span>
    </span>
  );
}

export interface AttentionRowHandlers {
  resendState: ResendState;
  resendError: string | null;
  onResend: () => void;
  /** `authVariant`: an Instagram row's way in, so the same tile reopens. */
  onReconnect: (platform: string, authVariant?: string | null) => void;
  onConnect: () => void;
  /** Starts a chat on `connectionId` with `message` as its first turn. */
  onChat: (message: string, connectionId: string) => void;
}

interface AttentionRowProps extends AttentionRowHandlers {
  item: AttentionItem;
}

/**
 * One attention row: tile, what is wrong and why, and its one action. A row
 * goes away only when its cause is fixed — there is no dismiss, because a
 * hidden broken token still stops posts.
 */
export function AttentionRow({ item, resendError, resendState, ...handlers }: AttentionRowProps) {
  const t = useDashboardIntl();
  const reason = item.action.kind === "resend" && resendState === "error" && resendError ? resendError : item.reason;
  return (
    <div
      data-testid="start-attention-row"
      data-key={item.key}
      className="flex min-w-0 items-center gap-3"
    >
      <LeadTile item={item} />
      <span className="sr-only">
        {item.tone === "broken"
          ? t("attention.tone.broken", "Broken:")
          : t("attention.tone.waiting", "Waiting on you:")}
      </span>
      <div className="min-w-0 flex-1">
        <p className="break-words text-[13.5px] font-medium text-foreground">{item.title}</p>
        <p className="text-[12.5px] text-muted-foreground">{reason}</p>
      </div>
      <RowAction item={item} resendState={resendState} {...handlers} />
    </div>
  );
}

function RowAction({
  item,
  resendState,
  onResend,
  onReconnect,
  onConnect,
  onChat,
}: { item: AttentionItem } & Omit<AttentionRowHandlers, "resendError">) {
  const t = useDashboardIntl();
  // A phone gets a 40px tap target by an invisible extension: the button looks the same in every row.
  const cls = cn(BTN_INK, BTN_SM, "shrink-0", "max-sm:relative max-sm:after:absolute max-sm:after:-inset-y-1.5 max-sm:after:-inset-x-1 max-sm:after:content-['']");
  const { action } = item;
  if (action.kind === "resend") {
    return (
      <button
        type="button"
        className={cls}
        onClick={() => {
          trackAttentionClick(item.key, null);
          onResend();
        }}
        disabled={resendState === "sending" || resendState === "sent"}
      >
        {resendState === "sending"
          ? t("attention.email.sending", "Sending…")
          : resendState === "sent"
            ? t("attention.email.sent", "Sent")
            : item.actionLabel}
      </button>
    );
  }
  if (action.kind === "chat") {
    return (
      <button
        type="button"
        className={cls}
        onClick={() => {
          trackAttentionClick(item.key, null);
          onChat(action.message, action.connectionId);
        }}
      >
        {item.actionLabel}
      </button>
    );
  }
  if (action.kind === "reconnect" || action.kind === "connect") {
    const platform = action.kind === "reconnect" ? action.platform : null;
    const authVariant = action.kind === "reconnect" ? action.authVariant : null;
    return (
      <button
        type="button"
        className={cls}
        onClick={() => {
          trackAttentionClick(item.key, platform);
          if (platform) onReconnect(platform, authVariant);
          else onConnect();
        }}
      >
        {item.actionLabel}
      </button>
    );
  }
  return (
    <Link href={action.href} className={cls} onClick={() => trackAttentionClick(item.key, action.href)}>
      {item.actionLabel}
    </Link>
  );
}
