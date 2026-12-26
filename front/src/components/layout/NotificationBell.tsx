"use client";

import { Bell } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { useIntl } from "react-intl";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { NotificationItem } from "@/components/notifications/NotificationItem";
import {
  markRead,
  useRecentNotifications,
  useUnreadNotificationCount,
} from "@/hooks/useNotifications";
import { cn } from "@/lib/utils";

/**
 * The header bell and its popup — the only notifications surface in the app
 * shell. "See all" at the foot of the panel is the way to /notifications.
 */
export function NotificationBell({ className }: { className?: string }) {
  const intl = useIntl();
  const [open, setOpen] = useState(false);
  const { count } = useUnreadNotificationCount();
  const { items, isLoading, setItems } = useRecentNotifications(open);

  const handleMarkOne = async (id: string) => {
    const stamp = new Date().toISOString();
    setItems(
      items.map((n) =>
        n.id === id && n.read_at === null ? { ...n, read_at: stamp } : n
      )
    );
    try {
      await markRead([id]);
    } catch {
      // best-effort; the next refresh will reconcile
    }
  };

  const handleMarkAll = async () => {
    if (count === 0) return;
    const stamp = new Date().toISOString();
    setItems(
      items.map((n) =>
        n.read_at === null ? { ...n, read_at: stamp } : n
      )
    );
    try {
      await markRead(null);
    } catch {
      /* noop */
    }
  };

  return (
    // Modal, as a menu is: a click outside closes it and does nothing else.
    <Popover open={open} onOpenChange={setOpen} modal>
      <PopoverTrigger asChild>
        <Button
          variant="ghost"
          size="icon"
          aria-label={intl.formatMessage({ id: "notifications.title", defaultMessage: "Notifications" })}
          data-testid="notification-bell"
          className={cn(
            "relative text-muted-foreground hover:text-foreground hover:bg-transparent",
            className
          )}
        >
          <Bell className="size-5" strokeWidth={1.5} />
          {count > 0 && (
            <span
              className="absolute -top-0.5 -right-0.5 inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-spot px-1 font-mono text-[10px] text-accent-foreground"
              aria-label={intl.formatMessage(
                {
                  id: "notifications.unread_badge",
                  defaultMessage: "{count, plural, one {# unread notification} other {# unread notifications}}",
                },
                { count },
              )}
              data-testid="notification-bell-badge"
            >
              {count > 99 ? "99+" : count}
            </span>
          )}
        </Button>
      </PopoverTrigger>
      <PopoverContent
        align="end"
        aria-label={intl.formatMessage({ id: "notifications.title", defaultMessage: "Notifications" })}
        // A phone: off the screen's left edge (it sat flush at x 0).
        className="flex w-80 max-w-[calc(100vw-1.5rem)] max-h-(--radix-popover-content-available-height) flex-col overflow-hidden p-0 [&_a]:-outline-offset-2"
        sideOffset={8}
        collisionPadding={12}
        onCloseAutoFocus={(event) => {
          // A followed notice may have focused its control on this very page
          // (auto top-up's fix): the bell must not take it back.
          const focused = document.activeElement;
          if (focused && focused !== document.body) event.preventDefault();
        }}
      >
        <div className="flex shrink-0 items-center justify-between border-b border-line2 px-3 py-2.5">
          <span className="text-[11px] text-faint">
            {intl.formatMessage({ id: "notifications.title", defaultMessage: "Notifications" })}
          </span>
          <button
            type="button"
            onClick={handleMarkAll}
            disabled={count === 0}
            className="tap-target text-xs pointer-coarse:-my-2.5 pointer-coarse:py-3.5 text-dim hover:text-spot-text disabled:opacity-40 disabled:cursor-not-allowed"
          >
            {intl.formatMessage({ id: "notifications.markAllRead", defaultMessage: "Mark all as read" })}
          </button>
        </div>
        <div className="min-h-0 max-h-96 flex-1 overflow-y-auto">
          {isLoading && items.length === 0 ? (
            <div className="px-3 py-6 text-center text-sm text-muted-foreground">
              {intl.formatMessage({ id: "common.loading", defaultMessage: "Loading..." })}
            </div>
          ) : items.length === 0 ? (
            <div className="px-3 py-8 text-center text-sm text-muted-foreground">
              {intl.formatMessage({ id: "notifications.empty", defaultMessage: "You're all caught up." })}
            </div>
          ) : (
            items.map((n) => (
              <NotificationItem
                key={n.id}
                notification={n}
                variant="compact"
                onMarkRead={handleMarkOne}
                onClick={() => setOpen(false)}
              />
            ))
          )}
        </div>
        <div className="shrink-0 border-t border-line2">
          <Link
            href="/notifications"
            className="block px-3 py-2.5 pointer-coarse:py-3.5 text-center text-[11px] text-dim hover:bg-spot-text/[0.05] hover:text-spot-text"
            onClick={() => setOpen(false)}
          >
            {intl.formatMessage({ id: "notifications.seeAll", defaultMessage: "See all" })}
          </Link>
        </div>
      </PopoverContent>
    </Popover>
  );
}
