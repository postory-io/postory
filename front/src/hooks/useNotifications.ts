"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  deleteNotifications,
  getUnreadNotificationCount,
  listNotifications,
  listRecentNotifications,
  markNotificationsRead,
} from "@/services/notifications";
import {
  NOTIFICATIONS_CHANGED_EVENT,
  type Notification,
  type PaginatedNotifications,
} from "@/types/notification";
import { useAuth } from "@/hooks/useAuth";

const REFRESH_INTERVAL_MS = 60_000;

function emitChanged() {
  window.dispatchEvent(new CustomEvent(NOTIFICATIONS_CHANGED_EVENT));
}

// --- The unread counter, polled ONCE no matter how many bells are on screen -- //
//
// The old per-mount effect meant one 60s interval, one focus listener and one
// request per copy of the badge, which made a second consumer anywhere on the
// page silently double the polling. Everything below is module state, so there
// is exactly one poller no matter how many mount; the hook is a subscription
// to it.

let sharedCount = 0;
const subscribers = new Set<(n: number) => void>();
let pollTimer: ReturnType<typeof setInterval> | null = null;

function publishCount(n: number) {
  sharedCount = n;
  subscribers.forEach((notify) => notify(n));
}

function fetchSharedCount() {
  getUnreadNotificationCount()
    .then(publishCount)
    // A failed read says nothing about the count: the last known one stays.
    .catch(() => {});
}

function startPolling() {
  if (pollTimer !== null) return;
  window.addEventListener("focus", fetchSharedCount);
  window.addEventListener(NOTIFICATIONS_CHANGED_EVENT, fetchSharedCount);
  pollTimer = setInterval(fetchSharedCount, REFRESH_INTERVAL_MS);
  fetchSharedCount();
}

function stopPolling() {
  if (pollTimer === null) return;
  window.removeEventListener("focus", fetchSharedCount);
  window.removeEventListener(NOTIFICATIONS_CHANGED_EVENT, fetchSharedCount);
  clearInterval(pollTimer);
  pollTimer = null;
  // Reset rather than keep the last value: the usual reason the last
  // subscriber left is a sign-out, and the next sign-in must not flash the
  // previous account's badge.
  sharedCount = 0;
}

function subscribeToCount(notify: (n: number) => void): () => void {
  subscribers.add(notify);
  startPolling();
  notify(sharedCount);
  return () => {
    subscribers.delete(notify);
    if (subscribers.size === 0) stopPolling();
  };
}

/**
 * Bell-counter hook. Polls every 60s, refreshes on window focus, and listens
 * for the in-app `postory:notifications-changed` event so mutations from
 * anywhere update the badge instantly.
 *
 * Safe to mount more than once — every consumer shares the single poller above.
 */
export function useUnreadNotificationCount(): {
  count: number;
  refresh: () => void;
} {
  const { user } = useAuth();
  // The route needs a verified email: an unverified user would only get a 401.
  const canRead = user?.is_email_verified === true;
  const [count, setCount] = useState(0);

  const refresh = useCallback(() => {
    if (!canRead) {
      setCount(0);
      return;
    }
    fetchSharedCount();
  }, [canRead]);

  useEffect(() => {
    if (!canRead) {
      setCount(0);
      return;
    }
    return subscribeToCount(setCount);
  }, [canRead]);

  return { count, refresh };
}

/**
 * Recent-N hook for the bell popup. Refetches when the popup opens
 * (caller toggles `enabled`) and on `notifications-changed`.
 */
export function useRecentNotifications(enabled: boolean): {
  items: Notification[];
  isLoading: boolean;
  refresh: () => void;
  setItems: (next: Notification[]) => void;
} {
  const [items, setItems] = useState<Notification[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const reqIdRef = useRef(0);

  const refresh = useCallback(() => {
    const reqId = ++reqIdRef.current;
    setIsLoading(true);
    listRecentNotifications(5)
      .then((next) => {
        if (reqId !== reqIdRef.current) return;
        setItems(next);
      })
      .catch(() => {
        if (reqId !== reqIdRef.current) return;
        setItems([]);
      })
      .finally(() => {
        if (reqId !== reqIdRef.current) return;
        setIsLoading(false);
      });
  }, []);

  useEffect(() => {
    if (!enabled) return;
    refresh();
    const onChanged = () => refresh();
    window.addEventListener(NOTIFICATIONS_CHANGED_EVENT, onChanged);
    return () =>
      window.removeEventListener(NOTIFICATIONS_CHANGED_EVENT, onChanged);
  }, [enabled, refresh]);

  return { items, isLoading, refresh, setItems };
}

interface UseNotificationsListOptions {
  page: number;
  pageSize?: number;
  unreadOnly?: boolean;
}

export function useNotificationsList({
  page,
  pageSize = 20,
  unreadOnly = false,
}: UseNotificationsListOptions) {
  const [data, setData] = useState<PaginatedNotifications | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const reqIdRef = useRef(0);

  const refresh = useCallback(() => {
    const reqId = ++reqIdRef.current;
    setIsLoading(true);
    setError(null);
    listNotifications({ page, pageSize, unreadOnly })
      .then((next) => {
        if (reqId !== reqIdRef.current) return;
        setData(next);
      })
      .catch((e) => {
        if (reqId !== reqIdRef.current) return;
        setError(e instanceof Error ? e.message : "Failed to load notifications");
      })
      .finally(() => {
        if (reqId !== reqIdRef.current) return;
        setIsLoading(false);
      });
  }, [page, pageSize, unreadOnly]);

  useEffect(() => {
    refresh();
    const onChanged = () => refresh();
    window.addEventListener(NOTIFICATIONS_CHANGED_EVENT, onChanged);
    return () =>
      window.removeEventListener(NOTIFICATIONS_CHANGED_EVENT, onChanged);
  }, [refresh]);

  return { data, isLoading, error, refresh };
}

/** Thin wrappers that emit the change event so other hooks resync. */
export async function markRead(ids?: string[] | null): Promise<void> {
  await markNotificationsRead(ids);
  emitChanged();
}

export async function deleteByIds(ids?: string[] | null): Promise<void> {
  await deleteNotifications(ids);
  emitChanged();
}
