"use client";

import { BellRing, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { FormattedMessage, useIntl } from "react-intl";
import { toast } from "sonner";

import { PageBody } from "@/components/layout/PageBody";
import { PageHeader } from "@/components/layout/PageHeader";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { EmptyState } from "@/components/ui/empty-state";
import { NotificationItem } from "@/components/notifications/NotificationItem";
import { NotificationsActions } from "@/components/notifications/NotificationsActions";
import { ConnectTelegramBanner } from "@/components/calendar/ConnectTelegramBanner";
import {
  deleteByIds,
  markRead,
  useNotificationsList,
} from "@/hooks/useNotifications";

const PAGE_SIZE = 20;

function buildPageHref(page: number): string {
  return page > 1 ? `/notifications?page=${page}` : "/notifications";
}

export default function NotificationsPage() {
  const intl = useIntl();
  const router = useRouter();
  const searchParams = useSearchParams();
  const pageParam = Number(searchParams.get("page") ?? "1");
  const page = Number.isFinite(pageParam) && pageParam > 0 ? pageParam : 1;

  const { data, isLoading, error, refresh } = useNotificationsList({
    page,
    pageSize: PAGE_SIZE,
  });

  // Memoized on the state-held `data`, so `selected` below recomputes only
  // when the list or the picks change.
  const items = useMemo(() => data?.items ?? [], [data]);
  const total = data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  // Deleting the last page's rows leaves the address past the end while
  // earlier pages still hold notifications: step back to the last one.
  const pastTheEnd =
    data !== null && data.page === page && items.length === 0 && total > 0 && page > totalPages;
  useEffect(() => {
    if (pastTheEnd) router.replace(buildPageHref(totalPages));
  }, [pastTheEnd, totalPages, router]);

  const [picked, setPicked] = useState<Set<string>>(new Set());

  // Only ids still on the page are selected. An unchanged intersection keeps
  // `picked`'s identity; a changed one is written back during render (no
  // effect), so ids that left the page — a page change, a refetch — are gone
  // for good and never come back ticked when their row returns.
  const selected = useMemo(() => {
    if (picked.size === 0) return picked;
    const live = new Set<string>();
    items.forEach((n) => {
      if (picked.has(n.id)) live.add(n.id);
    });
    return live.size === picked.size ? picked : live;
  }, [items, picked]);
  if (selected !== picked) setPicked(selected);

  const allSelected = items.length > 0 && selected.size === items.length;

  const toggleAll = () => {
    if (allSelected) {
      setPicked(new Set());
    } else {
      setPicked(new Set(items.map((n) => n.id)));
    }
  };

  const toggleOne = (id: string) => {
    // From the live selection, so ids no longer on the page fall away here.
    const next = new Set(selected);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setPicked(next);
  };

  const handleMarkAllRead = async () => {
    try {
      await markRead(null);
      refresh();
    } catch {
      toast.error(intl.formatMessage({ id: "notifications.error.mark_all_read", defaultMessage: "Couldn't mark all as read" }));
    }
  };

  const handleDeleteSelected = async () => {
    if (selected.size === 0) return;
    const ids = Array.from(selected);
    try {
      await deleteByIds(ids);
      setPicked(new Set());
      refresh();
    } catch {
      toast.error(intl.formatMessage({ id: "notifications.error.delete_selected", defaultMessage: "Couldn't delete selected" }));
    }
  };

  const handleDeleteAll = async () => {
    try {
      await deleteByIds(null);
      setPicked(new Set());
      refresh();
    } catch {
      toast.error(intl.formatMessage({ id: "notifications.error.delete_all", defaultMessage: "Couldn't delete notifications" }));
    }
  };

  const handleMarkOne = async (id: string) => {
    try {
      await markRead([id]);
      refresh();
    } catch {
      /* noop */
    }
  };

  const handleDeleteOne = async (id: string) => {
    try {
      await deleteByIds([id]);
      refresh();
    } catch {
      toast.error(intl.formatMessage({ id: "notifications.error.delete_one", defaultMessage: "Couldn't delete notification" }));
    }
  };

  const pages = useMemo(() => {
    const out: (number | "…")[] = [];
    const w = 1;
    out.push(1);
    if (page - w > 2) out.push("…");
    for (
      let p = Math.max(2, page - w);
      p <= Math.min(totalPages - 1, page + w);
      p++
    ) {
      out.push(p);
    }
    if (page + w < totalPages - 1) out.push("…");
    if (totalPages > 1) out.push(totalPages);
    // Dedupe consecutive
    return out.filter((v, i) => out[i - 1] !== v);
  }, [page, totalPages]);

  return (
    <PageBody width="narrow">
      <PageHeader
        title={<FormattedMessage id="notifications.title" defaultMessage="Notifications" />}
        actions={total > 0 && (
          <NotificationsActions
            unreadCount={data?.unread_count ?? 0}
            selectedCount={selected.size}
            allSelected={allSelected}
            onToggleAll={toggleAll}
            onMarkAllRead={handleMarkAllRead}
            onDeleteSelected={handleDeleteSelected}
            onDeleteAll={handleDeleteAll}
          />
        )}
      />

      <ConnectTelegramBanner
        storageKey="postory-notifications-telegram-banner-dismissed"
        className="mb-4 lg:w-full"
      />

      {/* List */}
      {isLoading && items.length === 0 ? (
        <p className="py-12 text-center text-sm text-muted-foreground">
          <FormattedMessage id="common.loading" defaultMessage="Loading..." />
        </p>
      ) : error ? (
        <div className="flex flex-col items-center gap-3 py-12 text-center">
          <p className="text-sm text-block-text">
            <FormattedMessage id="notifications.error.load" defaultMessage="Couldn't load notifications." />
          </p>
          <Button variant="outline" size="sm" onClick={refresh}>
            <FormattedMessage id="notifications.error.retry" defaultMessage="Try again" />
          </Button>
        </div>
      ) : items.length === 0 && total > 0 ? (
        // The step back to the last page is on its way; nothing here is "caught up".
        <p className="py-12 text-center text-sm text-muted-foreground">
          <FormattedMessage id="common.loading" defaultMessage="Loading..." />
        </p>
      ) : items.length === 0 ? (
        <EmptyState
          icon={BellRing}
          data-testid="notifications-empty"
          title={
            <FormattedMessage
              id="notifications.empty"
              defaultMessage="You're all caught up."
            />
          }
          description={
            <FormattedMessage
              id="notifications.empty_description"
              defaultMessage="Publishing results, reminders and channel alerts land here as they happen."
            />
          }
        />
      ) : (
        <div className="flex flex-col gap-1" data-testid="notifications-list">
          {items.map((n) => (
            <NotificationItem
              key={n.id}
              notification={n}
              variant="full"
              onMarkRead={handleMarkOne}
              leftSlot={
                <Checkbox
                  // The pseudo-element extends the checkbox's own hit area to
                  // 40x40 on touch without growing its 20px box — padding the
                  // wrapper instead would hand those taps to the row <Link>.
                  className="relative before:absolute before:-inset-2.5 before:content-[''] sm:before:content-none"
                  checked={selected.has(n.id)}
                  onCheckedChange={() => toggleOne(n.id)}
                  aria-label={intl.formatMessage({ id: "notifications.select_one", defaultMessage: "Select notification" })}
                />
              }
              rightSlot={
                <button
                  type="button"
                  onClick={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    handleDeleteOne(n.id);
                  }}
                  className="text-muted-foreground hover:text-block-text p-3 sm:p-1 pointer-coarse:p-3"
                  aria-label={intl.formatMessage({ id: "notifications.delete_one", defaultMessage: "Delete notification" })}
                >
                  <Trash2 className="size-4" />
                </button>
              }
            />
          ))}
        </div>
      )}

      {/* Pagination */}
      {totalPages > 1 && (
        <nav
          className="mt-8 flex items-center justify-center gap-1"
          data-testid="notifications-pager"
        >
          {page > 1 ? (
            <Link
              href={buildPageHref(page - 1)}
              className="px-3 py-2 pointer-coarse:py-2.5 rounded-md border border-border text-sm text-muted-foreground hover:text-foreground hover:border-spot-text/40 transition-colors"
            >
              <FormattedMessage id="notifications.pager.prev" defaultMessage="← Prev" />
            </Link>
          ) : (
            <span className="px-3 py-2 pointer-coarse:py-2.5 rounded-md border border-border text-sm text-muted-foreground/40 cursor-not-allowed">
              <FormattedMessage id="notifications.pager.prev" defaultMessage="← Prev" />
            </span>
          )}
          {pages.map((p, i) =>
            p === "…" ? (
              <span key={`e${i}`} className="px-2 text-sm text-muted-foreground">
                …
              </span>
            ) : p === page ? (
              <span
                key={p}
                aria-current="page"
                className="min-w-9 text-center px-3 py-2 pointer-coarse:min-w-10 pointer-coarse:py-2.5 rounded-md bg-accent text-accent-foreground text-sm font-medium"
              >
                {p}
              </span>
            ) : (
              <Link
                key={p}
                href={buildPageHref(p)}
                className="min-w-9 text-center px-3 py-2 pointer-coarse:min-w-10 pointer-coarse:py-2.5 rounded-md border border-border text-sm text-muted-foreground hover:text-foreground hover:border-spot-text/40 transition-colors"
              >
                {p}
              </Link>
            )
          )}
          {page < totalPages ? (
            <Link
              href={buildPageHref(page + 1)}
              className="px-3 py-2 pointer-coarse:py-2.5 rounded-md border border-border text-sm text-muted-foreground hover:text-foreground hover:border-spot-text/40 transition-colors"
            >
              <FormattedMessage id="notifications.pager.next" defaultMessage="Next →" />
            </Link>
          ) : (
            <span className="px-3 py-2 pointer-coarse:py-2.5 rounded-md border border-border text-sm text-muted-foreground/40 cursor-not-allowed">
              <FormattedMessage id="notifications.pager.next" defaultMessage="Next →" />
            </span>
          )}
        </nav>
      )}
    </PageBody>
  );
}
