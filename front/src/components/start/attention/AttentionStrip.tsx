"use client";

import { ChevronDown, CircleAlert, RefreshCw, TriangleAlert } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { useIntl } from "react-intl";

import { BTN_GHOST, BTN_SM, FOCUS, HAIR_T, HOME_CARD } from "@/components/cards/cardStyles";
import { ConnectAccountsModal } from "@/components/connectors/ConnectAccountsModal";
import { PlatformConnectModal } from "@/components/connectors/PlatformConnectModal";
import { connectKeyFor, type ConnectKey } from "@/lib/connectablePlatforms";
import { cn } from "@/lib/utils";

import { AttentionRow } from "./AttentionRow";
import type { AttentionState } from "./useAttention";
import { useAttentionChat } from "./useAttentionChat";
import { useDashboardIntl } from "./useDashboardIntl";

/** The chip's tone: a soft warning wash, red-edged when something is broken. */
const CHIP_TONE = {
  broken: "bg-block/10 text-block-text inset-ring inset-ring-block/30 hover:bg-block/15",
  waiting: "bg-wait/10 text-wait-text inset-ring inset-ring-wait/30 hover:bg-wait/15",
} as const;
const CHIP = "flex h-8 min-w-0 max-w-full items-center gap-1.5 rounded-full px-2.5 text-[13px] font-medium transition-colors";

interface AttentionStripProps {
  attention: AttentionState;
  /** After a (re)connect lands — re-read the rows and the user. */
  onConnected: () => void;
}

/**
 * The top bar's notices (the frame's `notices` slot, `TopBarNotices`): a small
 * warning chip at the bar's start. Nothing when nothing is wrong; one item says
 * its own title ("Reconnect @v — publishing paused"), several say their count;
 * below sm the count alone. A click opens every notice as a list under the
 * chip, each with its action (capped at `min(60dvh, 420px)`, it scrolls).
 * `data-ready` says the first read answered (e2e).
 */
export function AttentionStrip({ attention, onConnected }: AttentionStripProps) {
  const intl = useIntl();
  const t = useDashboardIntl();
  const { items, ready, failed, refresh, resendState, resendError, resend } = attention;
  const [open, setOpen] = useState(false);
  const [reconnect, setReconnect] = useState<ConnectKey | null>(null);
  const [connectOpen, setConnectOpen] = useState(false);
  const boxRef = useRef<HTMLElement>(null);
  const chipRef = useRef<HTMLButtonElement>(null);
  const listId = useId();
  const startChat = useAttentionChat();

  // A click outside the chip or Escape closes the list (a dialog it opened
  // portals outside the chip, and keeps its own state).
  useEffect(() => {
    if (!open) return;
    const onPointer = (event: PointerEvent) => {
      if (!boxRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  // The pressed button goes with the list: the chip keeps the focus a dialog gives back.
  const closeToChip = () => {
    chipRef.current?.focus();
    setOpen(false);
  };
  const handlers = {
    resendState,
    resendError,
    onResend: () => void resend(),
    onReconnect: (platform: string, authVariant?: string | null) => {
      closeToChip();
      setReconnect(connectKeyFor(platform, authVariant));
    },
    onConnect: () => {
      closeToChip();
      setConnectOpen(true);
    },
    onChat: (message: string, connectionId: string) => {
      setOpen(false);
      startChat(message, connectionId);
    },
  };
  const broken = items.some((item) => item.tone === "broken");
  const hasResend = items.some((item) => item.action.kind === "resend");
  const resendAnnouncement =
    resendState === "sending"
      ? t("attention.email.sending", "Sending…")
      : resendState === "sent"
        ? t("attention.email.sent_status", "Verification email sent")
        : resendState === "error"
          ? (resendError ?? "")
          : "";
  const count = intl.formatMessage(
    {
      id: "start.attention.chip",
      defaultMessage: "{count, plural, one {# needs attention} other {# need attention}}",
    },
    { count: items.length },
  );

  return (
    <section
      ref={boxRef}
      data-testid="start-attention"
      data-ready={ready ? "true" : "false"}
      aria-label={t("attention.title", "Needs attention")}
      className="relative flex min-w-0 shrink empty:hidden"
    >
      {failed ? (
        <div role="status" className={cn(CHIP, "bg-muted/60 pr-1 text-muted-foreground")}>
          <CircleAlert aria-hidden className="size-4 shrink-0" />
          <span className="min-w-0 truncate max-lg:sr-only">
            {intl.formatMessage({
              id: "start.attention.load_error",
              defaultMessage: "Couldn’t check what needs your attention.",
            })}
          </span>
          <button
            type="button"
            className={cn(BTN_GHOST, BTN_SM, "rounded-full")}
            onClick={refresh}
          >
            <RefreshCw aria-hidden />
            {t("common.retry", "Retry")}
          </button>
        </div>
      ) : items.length > 0 ? (
        <button
          ref={chipRef}
          type="button"
          onClick={() => setOpen((value) => !value)}
          aria-expanded={open}
          aria-controls={listId}
          data-testid="start-attention-chip"
          data-tone={broken ? "broken" : "waiting"}
          className={cn(CHIP, CHIP_TONE[broken ? "broken" : "waiting"], FOCUS)}
        >
          <TriangleAlert aria-hidden className="size-4 shrink-0" />
          {/* Phones: the icon and the number (the words read out); from sm one notice's title, or the count. */}
          <span aria-hidden className="tabular-nums sm:hidden">{items.length}</span>
          {items.length === 1 ? (
            <>
              <span className="min-w-0 truncate max-sm:hidden sm:max-w-[22rem]">{items[0].title}</span>
              <span className="sr-only sm:hidden">{count}</span>
            </>
          ) : (
            <span className="min-w-0 truncate max-sm:sr-only">{count}</span>
          )}
          <ChevronDown aria-hidden className={cn("size-3.5 shrink-0 transition-transform max-sm:hidden", open && "rotate-180")} />
        </button>
      ) : null}

      {open && items.length > 0 && (
        <ul
          id={listId}
          data-testid="start-attention-list"
          data-topbar-panel
          className={cn(
            HOME_CARD,
            // Hangs off the chip's right edge (the chip leads the bar's right-hand group); a
            // phone pins it under the bar with 12px gutters, as the Setup panel.
            "absolute right-0 top-full z-50 mt-2 max-h-[min(60dvh,420px)] w-[min(calc(100vw-2rem),28rem)] overflow-y-auto rounded-[14px] px-1 shadow-lg",
            "max-sm:fixed max-sm:inset-x-3 max-sm:top-[var(--app-topbar-h,3.25rem)] max-sm:w-auto",
          )}
          // Following a row's link leaves the list behind: it lives in the top bar, which stays.
          onClick={(event) => {
            if ((event.target as HTMLElement).closest("a")) setOpen(false);
          }}
        >
          {items.map((item, index) => (
            <li key={item.id} className={cn("px-2 py-2.5", index > 0 && HAIR_T)}>
              <AttentionRow item={item} {...handlers} />
            </li>
          ))}
        </ul>
      )}

      {/* Mounted with the resend row, before anything changes, so the change is announced. */}
      {hasResend && (
        <span className="sr-only" role="status" aria-live="polite" data-testid="start-attention-resend-status">
          {resendAnnouncement}
        </span>
      )}
      {reconnect && (
        <PlatformConnectModal
          platform={reconnect}
          open
          onOpenChange={(next) => {
            if (!next) setReconnect(null);
          }}
          onConnected={() => {
            setReconnect(null);
            onConnected();
          }}
          entryPoint="start_attention"
        />
      )}
      <ConnectAccountsModal
        open={connectOpen}
        onOpenChange={setConnectOpen}
        onConnected={onConnected}
        entryPoint="start_attention"
      />
    </section>
  );
}
