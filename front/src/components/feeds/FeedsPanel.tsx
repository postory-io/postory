"use client";

import { useCallback, useEffect, useState } from "react";
import { useIntl } from "react-intl";
import { Loader2 } from "lucide-react";
import { toast } from "sonner";

import { FeedCard } from "@/components/feeds/FeedCard";
import { FeedCreateCard, accountLabel } from "@/components/feeds/FeedCreateCard";
import { checkToast, refusalText } from "@/components/feeds/feedText";
import { AFTER_CHECK_READS, useFeedDrafting } from "@/components/feeds/useFeedDrafting";
import { Button } from "@/components/ui/button";
import { isLimitError } from "@/services/apiEvents";
import { listConnectors } from "@/services/connectors";
import { slotsOffAmong } from "@/lib/postingSlots";
import {
  checkFeed,
  createFeed,
  deleteFeed,
  listFeeds,
  updateFeed,
  type Feed,
  type FeedMode,
  type FeedsResponse,
} from "@/services/feeds";
import type { ConnectorResponse } from "@/types/connector";

/**
 * Settings → Feeds: RSS / Atom feeds whose new items become post
 * drafts through the Studio writer (`back/app/services/feeds`). Polled hourly;
 * Check now reads one at once. Drafts land in Drafts, and a notification says
 * so.
 */
export function FeedsPanel() {
  const intl = useIntl();
  const [data, setData] = useState<FeedsResponse | null>(null);
  const [accounts, setAccounts] = useState<ConnectorResponse[]>([]);
  const [suspended, setSuspended] = useState<ConnectorResponse[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [creating, setCreating] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [versions, setVersions] = useState<Record<string, number>>({});

  const fetchAll = useCallback(
    () =>
      Promise.all([listFeeds(), listConnectors()]).then(([feeds, connectors]) => ({
        feeds,
        // Suspended accounts are hidden from every picker (over the plan's cap);
        // a feed's card still names its own, with why.
        connectors: connectors.connectors.filter((c) => !c.suspended),
        suspended: connectors.connectors.filter((c) => c.suspended),
      })),
    []
  );

  const load = useCallback(async () => {
    setIsLoading(true);
    try {
      const answer = await fetchAll();
      setData(answer.feeds);
      setAccounts(answer.connectors);
        setSuspended(answer.suspended);
      setFailed(false);
    } catch (error) {
      console.error("Could not load feeds", error);
      setFailed(true);
    } finally {
      setIsLoading(false);
    }
  }, [fetchAll]);

  useEffect(() => {
    let active = true;
    fetchAll()
      .then((answer) => {
        if (!active) return;
        setData(answer.feeds);
        setAccounts(answer.connectors);
        setSuspended(answer.suspended);
      })
      .catch((error) => {
        console.error("Could not load feeds", error);
        if (active) setFailed(true);
      })
      .finally(() => active && setIsLoading(false));
    return () => {
      active = false;
    };
  }, [fetchAll]);

  const replace = useCallback(
    (feed: Feed) =>
      setData((current) => (current ? { ...current, feeds: current.feeds.map((row) => (row.id === feed.id ? feed : row)) } : current)),
    []
  );

  const bump = useCallback((id: string) => setVersions((current) => ({ ...current, [id]: (current[id] ?? 0) + 1 })), []);

  // While the worker writes a feed's drafts, its card and Items follow along.
  const follow = useFeedDrafting(
    useCallback(
      (feed: Feed) => {
        replace(feed);
        bump(feed.id);
      },
      [replace, bump]
    )
  );

  // Every card, once a check's drafting settles: lifting a credits pause or
  // spending credits changes the user's other feeds too.
  const refreshList = useCallback(async () => {
    try {
      const feeds = await listFeeds();
      setData(feeds);
    } catch (error) {
      console.error("Could not reload feeds", error);
    }
  }, []);

  const run = async (feed: Feed, action: () => Promise<void>, fallback: string) => {
    setBusyId(feed.id);
    try {
      await action();
    } catch (error) {
      // The limit dialog is already open for a plan limit.
      if (!isLimitError(error)) toast.error(refusalText(intl, error, fallback));
    } finally {
      setBusyId(null);
    }
  };

  const handleCreate = async (input: { url: string; connection_ids: string[]; mode: FeedMode }) => {
    setCreating(true);
    try {
      const created = await createFeed(input);
      setData((current) => (current ? { ...current, feeds: [created.feed, ...current.feeds] } : current));
      toast.success(
        intl.formatMessage(
          {
            id: "feeds.created",
            defaultMessage:
              "Feed added. {seeded, plural, =0 {} one {# item already there was marked as seen. } other {# items already there were marked as seen. }}New items become drafts.",
          },
          { seeded: created.poll.seeded }
        )
      );
      return true;
    } catch (error) {
      // The limit dialog is already open for a plan limit.
      if (!isLimitError(error)) toast.error(refusalText(intl, error, intl.formatMessage({ id: "feeds.create_error", defaultMessage: "Could not add the feed." })));
      return false;
    } finally {
      setCreating(false);
    }
  };

  const handleCheck = (feed: Feed) =>
    run(feed, async () => {
      const answer = await checkFeed(feed.id);
      replace(answer.feed);
      bump(feed.id);
      const said = checkToast(intl, answer.poll, answer.feed);
      if (said.kind === "error") toast.error(said.text);
      else if (said.kind === "info") toast.info(said.text);
      else toast.success(said.text);
      // One read at least: the worker may pause the feeds (out of credits) just after the answer.
      if (answer.poll.status !== "failed") void follow(answer.feed, { minReads: AFTER_CHECK_READS }).then(refreshList);
    }, intl.formatMessage({ id: "feeds.check_error", defaultMessage: "Could not check the feed." }));

  const handleToggle = (feed: Feed) =>
    run(feed, async () => {
      const turningOn = !(feed.is_active && !feed.paused_reason);
      const updated = await updateFeed(feed.id, { is_active: turningOn });
      replace(updated);
      bump(feed.id);
      // Turning on kicks a check in the worker: follow it, then the drafts it writes.
      if (turningOn) void follow(updated, { minReads: 2 }).then(refreshList);
    },
      intl.formatMessage({ id: "feeds.update_error", defaultMessage: "Could not change the feed." }));

  const handleMode = (feed: Feed, mode: FeedMode) =>
    run(feed, async () => replace(await updateFeed(feed.id, { mode })),
      intl.formatMessage({ id: "feeds.update_error", defaultMessage: "Could not change the feed." }));

  const handleDelete = (feed: Feed) =>
    run(feed, async () => {
      await deleteFeed(feed.id);
      setData((current) => (current ? { ...current, feeds: current.feeds.filter((row) => row.id !== feed.id) } : current));
    }, intl.formatMessage({ id: "feeds.delete_error", defaultMessage: "Could not delete the feed." }));

  if (isLoading) {
    return (
      <div className="flex justify-center py-8">
        <Loader2 className="size-6 animate-spin text-muted-foreground" />
      </div>
    );
  }

  if (failed || !data) {
    return (
      <div role="alert" className="flex items-center justify-between gap-4 rounded-2xl border border-destructive/30 p-4 text-sm">
        <span>{intl.formatMessage({ id: "feeds.load_error", defaultMessage: "Could not load your feeds." })}</span>
        <Button variant="outline" onClick={() => void load()}>
          {intl.formatMessage({ id: "feeds.retry", defaultMessage: "Retry" })}
        </Button>
      </div>
    );
  }

  const names = new Map(accounts.map((account) => [account.id, accountLabel(account)]));
  const pausedNames = new Map(suspended.map((account) => [account.id, accountLabel(account)]));

  return (
    <div className="flex flex-col gap-6" data-testid="feeds-panel">
      <FeedCreateCard
        accounts={accounts}
        maxAccounts={data.max_accounts}
        busy={creating}
        disabled={data.feeds.length >= data.max_feeds}
        onCreate={handleCreate}
      />
      {data.feeds.length === 0 ? (
        <p className="text-sm text-muted-foreground" data-testid="feeds-empty">
          {intl.formatMessage({ id: "feeds.empty", defaultMessage: "No feeds yet." })}
        </p>
      ) : (
        data.feeds.map((feed) => (
          <FeedCard
            key={feed.id}
            feed={feed}
            accountNames={feed.connection_ids.flatMap((id) => names.get(id) ?? [])}
            pausedAccountNames={feed.connection_ids.flatMap((id) => pausedNames.get(id) ?? [])}
            slotsOff={slotsOffAmong(feed.connection_ids, accounts).length > 0}
            maxFeeds={data.max_feeds}
            busy={busyId === feed.id}
            version={versions[feed.id] ?? 0}
            onCheck={() => handleCheck(feed)}
            onToggle={() => handleToggle(feed)}
            onMode={(mode) => handleMode(feed, mode)}
            onDelete={() => handleDelete(feed)}
          />
        ))
      )}
    </div>
  );
}
