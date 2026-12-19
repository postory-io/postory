"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, type MouseEvent } from "react";
import { useIntl } from "react-intl";
import { TimeAgo } from "@/components/ui/time-ago";
import { cn } from "@/lib/utils";
import type { Notification } from "@/types/notification";
// The notification type → variant mapping (icon, colour, destinations) lives
// beside this file; the row component only renders what it returns.
import { getVariant } from "./notificationVariant";
import { Hint } from "@/components/ui/tooltip";

function isPlainPrimaryClick(event: MouseEvent): boolean {
  return (
    event.button === 0 &&
    !event.metaKey &&
    !event.ctrlKey &&
    !event.shiftKey &&
    !event.altKey
  );
}

interface NotificationItemProps {
  notification: Notification;
  /** Compact = popup row; Full = /notifications page row. */
  variant?: "compact" | "full";
  onMarkRead?: (id: string) => void;
  /** Hover dwell that triggers mark-read in compact (popup) mode. */
  hoverMarkReadMs?: number;
  onClick?: () => void;
  /** Optional checkbox slot rendered before the icon (full variant only). */
  leftSlot?: React.ReactNode;
  /** Per-row delete button etc. */
  rightSlot?: React.ReactNode;
}

const HOVER_MS_DEFAULT = 500;

export function NotificationItem({
  notification,
  variant = "full",
  onMarkRead,
  hoverMarkReadMs = HOVER_MS_DEFAULT,
  onClick,
  leftSlot,
  rightSlot,
}: NotificationItemProps) {
  const router = useRouter();
  const intl = useIntl();
  const isUnread = notification.read_at === null;
  const v = getVariant(notification, intl);
  const Icon = v.icon;
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const firedRef = useRef(false);

  // Reset the "already fired for this row" guard when the row transitions
  // back to unread (would only happen if the user marks it unread elsewhere).
  useEffect(() => {
    if (isUnread) firedRef.current = false;
  }, [isUnread]);

  useEffect(() => {
    return () => {
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, []);

  const armHover = () => {
    if (variant !== "compact") return;
    if (!isUnread) return;
    if (firedRef.current) return;
    if (!onMarkRead) return;
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => {
      firedRef.current = true;
      onMarkRead(notification.id);
    }, hoverMarkReadMs);
  };

  const cancelHover = () => {
    if (timerRef.current) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  };

  /**
   * A notification can deep-link to client-owned query state on the page
   * already open (for example /calendar?view=list&focus=...). Avoid asking the
   * App Router for an RSC transition in that case; it is the same failure mode
   * as the calendar view controls.
   */
  const samePageQueryChange = (href: string): string | null => {
    const target = new URL(href, window.location.href);
    const isSamePage =
      target.origin === window.location.origin &&
      target.pathname === window.location.pathname &&
      target.search !== window.location.search &&
      target.hash === window.location.hash;
    return isSamePage ? `${target.pathname}${target.search}${target.hash}` : null;
  };

  const handleClick = (e: MouseEvent) => {
    if (isUnread && onMarkRead && !firedRef.current) {
      firedRef.current = true;
      onMarkRead(notification.id);
    }
    onClick?.();
    if (!v.href) {
      e.preventDefault();
      return;
    }

    // Modified clicks remain normal links.
    const samePage = isPlainPrimaryClick(e) ? samePageQueryChange(v.href) : null;
    if (samePage) {
      e.preventDefault();
      window.history.pushState(null, "", samePage);
    }
  };

  // The row is itself an <a>, so the second CTA is a button (a nested anchor is
  // invalid markup) that navigates the same two ways the row does.
  const handleSecondaryClick = (e: MouseEvent) => {
    if (!v.secondary) return;
    e.preventDefault();
    e.stopPropagation();
    if (isUnread && onMarkRead && !firedRef.current) {
      firedRef.current = true;
      onMarkRead(notification.id);
    }
    onClick?.();
    if (v.secondary.external) {
      // Off-origin, and validated as a post permalink by `externalLink`. A new tab
      // with `noopener` — the row is inside our app and must not hand the
      // opener to another origin. Not a nested <a>: the row is itself an
      // anchor, so this stays a button.
      window.open(v.secondary.href, "_blank", "noopener,noreferrer");
      return;
    }
    const samePage = samePageQueryChange(v.secondary.href);
    if (samePage) {
      window.history.pushState(null, "", samePage);
      return;
    }
    router.push(v.secondary.href);
  };

  const rowClass = cn(
    "flex items-start gap-3 px-3 py-2.5 transition-colors",
    isUnread ? "bg-muted/40" : "bg-transparent",
    v.href ? "hover:bg-muted cursor-pointer" : "",
    variant === "compact" ? "border-b last:border-b-0" : "rounded-md"
  );

  const rowBody = (
    <>
      {leftSlot ? (
        // The slot's control (the page's row checkbox) sits inside the row's
        // <a>: a click there must neither reach the row's handler nor follow
        // its link. Cancelled here, as it bubbles out of the slot, never in the
        // control's own onClick — Radix skips its toggle on a prevented click.
        <div
          className="pt-0.5"
          onClick={(e) => {
            e.preventDefault();
            e.stopPropagation();
          }}
        >
          {leftSlot}
        </div>
      ) : null}
      <div className={cn("mt-0.5 shrink-0", v.iconClass)}>
        <Icon className="size-4" />
      </div>
      <div className="min-w-0 flex-1">
        <div className="flex items-start justify-between gap-2">
          <Hint content={variant === "compact" ? v.title : null} clipped tapToOpen={false}>
            <p
              className={cn(
                "text-sm leading-snug",
                // The popup row stays short (its "See all" leads to the full
                // page) but keeps two title lines at every width: one truncated
                // line drops the word that says what happened in longer
                // translations ("…") and the account/platform on
                // phones (no hover hint on touch). The /notifications page
                // shows the whole title.
                variant === "compact" ? "line-clamp-2" : "break-words",
                isUnread ? "font-medium" : "text-muted-foreground"
              )}
            >
              {v.title}
            </p>
          </Hint>
          {isUnread && (
            <span
              className="mt-1.5 size-2 shrink-0 rounded-full bg-spot"
              aria-label={intl.formatMessage({ id: "notifications.unread_dot", defaultMessage: "unread" })}
            />
          )}
        </div>
        {v.body ? (
          // An alert's body often ends in its action line ("…until this is
          // fixed."), so the full page never clamps it; the popup does and
          // shows the whole text on hover.
          <Hint content={variant === "compact" ? v.body : null} clipped tapToOpen={false}>
            <p
              className={cn(
                "mt-0.5 text-xs text-muted-foreground",
                variant === "compact"
                  ? "line-clamp-2"
                  : "break-words"
              )}
            >
              {v.body}
            </p>
          </Hint>
        ) : null}
        {v.secondary ? (
          <button
            type="button"
            data-testid="notification-secondary-cta"
            data-href={v.secondary.href}
            data-external={v.secondary.external ? "true" : undefined}
            onClick={handleSecondaryClick}
            className="mt-1 text-xs font-medium text-foreground underline underline-offset-2 hover:text-spot-text"
          >
            {v.secondary.label}
          </button>
        ) : null}
        <p className="mt-1 text-xs text-muted-foreground sm:text-[11px] sm:leading-normal">
          <TimeAgo date={notification.created_at} />
        </p>
      </div>
      {rightSlot ? <div className="ml-2 shrink-0">{rightSlot}</div> : null}
    </>
  );

  // Hover handlers go on the OUTER wrapper so they fire as soon as the
  // pointer enters the row, regardless of which child element it lands on.
  // Using onMouseOver/onMouseOut (which bubble) instead of enter/leave is
  // intentional: it keeps the timer armed even when the user nudges the
  // pointer between child nodes.
  if (v.href) {
    return (
      <Link
        href={v.href}
        onClick={handleClick}
        onMouseEnter={armHover}
        onMouseLeave={cancelHover}
        className={cn("block", rowClass)}
        data-testid="notification-item"
        data-unread={isUnread}
      >
        {rowBody}
      </Link>
    );
  }
  return (
    <div
      role="button"
      tabIndex={-1}
      onClick={handleClick}
      onMouseEnter={armHover}
      onMouseLeave={cancelHover}
      className={rowClass}
      data-testid="notification-item"
      data-unread={isUnread}
    >
      {rowBody}
    </div>
  );
}
