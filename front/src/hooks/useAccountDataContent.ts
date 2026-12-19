"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import {
  defaultAccountDataApi,
  subscribeAccountDataChanges,
  type AccountDataApi,
} from "@/services/accountData";
import type {
  AccountDataFeedItem,
  AccountDataFeedStream,
  AccountDataStreamCoverage,
} from "@/types/accountData";

const PAGE_SIZE = 50;

export interface UseAccountDataContentOptions {
  api?: AccountDataApi;
  enabled?: boolean;
  pageSize?: number;
  /**
   * Free-text filter, already debounced by the caller. Every change resets the
   * stream to its first page — a cursor from the unfiltered feed means nothing
   * inside a filtered one.
   */
  query?: string;
  /**
   * `received_replies` only: `true` answered, `false` unanswered, omitted both.
   * Part of the request like `query`, so a change resets to the first page.
   */
  answered?: boolean;
  /** `received_replies` only: `failed` = replies whose answer failed to send. */
  answer?: "failed";
}

export interface UseAccountDataContentReturn<
  S extends AccountDataFeedStream = AccountDataFeedStream,
> {
  items: AccountDataFeedItem<S>[];
  hasMore: boolean;
  loading: boolean;
  loadingMore: boolean;
  error: Error | null;
  coverage: AccountDataStreamCoverage | null;
  loadMore: () => void;
  reload: () => void;
}

/**
 * One stream of the archive, keyset-paged on `(posted_at, id)`.
 *
 * Replaces the older `useXImportedContent`, which advanced posts and
 * replies on ONE shared offset — so a deeper reply archive silently stopped
 * paging once the posts ran out. Each stream now has its own cursor, and each
 * mount of this hook owns exactly one stream.
 *
 * `received_replies` pages on the same `(posted_at, id)` keyset — its items
 * carry `timestamp` for exactly that — so it is a stream of this hook too, and
 * the item type follows the stream.
 */
export function useAccountDataContent<S extends AccountDataFeedStream>(
  connectionId: string | null,
  stream: S,
  options: UseAccountDataContentOptions = {},
): UseAccountDataContentReturn<S> {
  const {
    api = defaultAccountDataApi,
    enabled = true,
    pageSize = PAGE_SIZE,
    query = "",
    answered,
    answer,
  } = options;
  // Trimmed once, here, so "foo" and "foo " are one search rather than two
  // round trips and two cache generations.
  const q = query.trim();

  const [items, setItems] = useState<AccountDataFeedItem<S>[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState<boolean>(!!connectionId && enabled);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  const [coverage, setCoverage] = useState<AccountDataStreamCoverage | null>(null);

  const genRef = useRef(0);
  const inFlightRef = useRef(false);
  const apiRef = useRef(api);
  apiRef.current = api;

  const fetchFirstPage = useCallback(async () => {
    if (!connectionId || !enabled) return;
    const gen = genRef.current;
    inFlightRef.current = true;
    try {
      const page = await apiRef.current.getContent(connectionId, {
        stream,
        limit: pageSize,
        ...(q ? { q } : {}),
        ...(answered !== undefined ? { answered } : {}),
        ...(answer ? { answer } : {}),
      });
      if (gen !== genRef.current) return;
      // The server shapes items by the `stream` it was asked for — the one
      // this mount owns — so the narrowing is the request, not a guess.
      setItems(page.items as AccountDataFeedItem<S>[]);
      setHasMore(page.has_more);
      setCoverage(page.coverage);
      setError(null);
    } catch (e) {
      if (gen !== genRef.current) return;
      setError(e instanceof Error ? e : new Error(String(e)));
    } finally {
      if (gen === genRef.current) setLoading(false);
      inFlightRef.current = false;
    }
  }, [answer, answered, connectionId, enabled, pageSize, q, stream]);

  useEffect(() => {
    // Bumping the generation is what makes a stale response harmless: a reply
    // to an older query returns into `gen !== genRef.current` and is dropped,
    // so fast typing can never let an out-of-order page overwrite a newer one.
    genRef.current += 1;
    /* eslint-disable react-hooks/set-state-in-effect */
    setItems([]);
    setHasMore(false);
    setCoverage(null);
    setError(null);
    setLoading(!!connectionId && enabled);
    /* eslint-enable react-hooks/set-state-in-effect */
    inFlightRef.current = false;
    if (!connectionId || !enabled) return;
    void fetchFirstPage();
    return () => {
      genRef.current += 1;
    };
  }, [connectionId, enabled, fetchFirstPage]);

  // An import that just landed changed exactly this list. Reloading the first
  // page (not the whole accumulated stack) keeps the head fresh without
  // throwing away what the user already scrolled past.
  useEffect(() => {
    if (!connectionId || !enabled) return;
    return subscribeAccountDataChanges((changed) => {
      if (changed !== connectionId) return;
      void fetchFirstPage();
    });
  }, [connectionId, enabled, fetchFirstPage]);

  const loadMore = useCallback(() => {
    if (!connectionId || !enabled || !hasMore || inFlightRef.current) return;
    const last = items[items.length - 1];
    if (!last) return;
    const seenIds = new Set(items.map((item) => item.id));
    const gen = genRef.current;
    inFlightRef.current = true;
    setLoadingMore(true);
    apiRef.current
      .getContent(connectionId, {
        stream,
        limit: pageSize,
        // `before_id` ALWAYS, `before_posted_at` only when the last row has a
        // date. An undated tail (X returns items we could not parse a timestamp
        // for) sorts last; sending the id alone is what tells the server to
        // continue inside it. Dropping both re-served page 1 with
        // `has_more: true` and the sentinel span-looped on it.
        ...(last.timestamp ? { before_posted_at: last.timestamp } : {}),
        before_id: last.id,
        // The filter travels with the cursor: the server applies it to the
        // base query, before the keyset predicate, so this keeps walking the
        // matches instead of dropping back into the unfiltered feed.
        ...(q ? { q } : {}),
        ...(answered !== undefined ? { answered } : {}),
        ...(answer ? { answer } : {}),
      })
      .then((page) => {
        if (gen !== genRef.current) return;
        const fresh = (page.items as AccountDataFeedItem<S>[]).filter(
          (item) => !seenIds.has(item.id),
        );
        setItems((prev) => [...prev, ...fresh]);
        // A page that adds no new id cannot move the cursor: whatever the
        // server says about `has_more`, asking again would fetch the same rows.
        setHasMore(fresh.length > 0 && page.has_more);
        setCoverage(page.coverage);
      })
      .catch((e: unknown) => {
        if (gen !== genRef.current) return;
        setError(e instanceof Error ? e : new Error(String(e)));
      })
      .finally(() => {
        if (gen === genRef.current) setLoadingMore(false);
        inFlightRef.current = false;
      });
  }, [answer, answered, connectionId, enabled, hasMore, items, pageSize, q, stream]);

  const reload = useCallback(() => {
    void fetchFirstPage();
  }, [fetchFirstPage]);

  return { items, hasMore, loading, loadingMore, error, coverage, loadMore, reload };
}
