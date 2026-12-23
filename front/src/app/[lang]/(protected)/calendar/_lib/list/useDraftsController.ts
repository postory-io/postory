"use client";

import { useMemo, useState } from "react";
import { useIntl } from "react-intl";
import { toast } from "sonner";
import { deleteAllPostsByStatus } from "@/services/posts";
import { usePostsDensity } from "@/components/post/usePostsDensity";
import { useDraftFilters, type PostsListAccountFilter } from "./useDraftFilters";
import { useDraftsFeed } from "./useDraftsFeed";
import { useDraftDeepLinks } from "./useDraftDeepLinks";
import { accountLabel } from "@/lib/platformNames";
import { apiErrorText } from "@/lib/apiErrorText";
import { ApiError } from "@/services/api";

export function useDraftsController(accountFilter: PostsListAccountFilter) {
  const intl = useIntl();
  const filters = useDraftFilters(accountFilter);
  const feed = useDraftsFeed(filters);
  const deepLinks = useDraftDeepLinks(filters, feed);
  const { connectors, filterConnectionId, queryParam, setQueryParam,
    dateFrom, dateTo, setDateRange } = filters;
  const { scheduledCounts, loadPosts, isRefetching } = feed;
  const [density, setDensity] = usePostsDensity();
  const [isRemoveAllOpen, setIsRemoveAllOpen] = useState(false);
  const [isRemovingAll, setIsRemovingAll] = useState(false);
  // Remove All deletes the whole Archive for good, so it is offered only while
  // the whole Archive is what shows: read just now, with no filter hiding a part.
  const canRemoveAll = filters.statusParam === "archived" && !filters.hasActiveFilter
    && feed.isCurrent && feed.posts.length > 0;
  const handleRemoveAll = async () => {
    if (!canRemoveAll) return
    setIsRemovingAll(true)
    try {
      await deleteAllPostsByStatus("archived")
      setIsRemoveAllOpen(false)
      loadPosts()
    } catch (err) {
      console.error("Failed to remove all archived posts:", err)
      toast.error(intl.formatMessage({ id: "posts.card.delete_failed", defaultMessage: "Couldn’t delete" }), {
        description: err instanceof ApiError ? apiErrorText(err, intl) : undefined,
      })
    } finally {
      setIsRemovingAll(false)
    }
  }

  // Posts with a delivery still to go out, and posts with one that failed: one
  // per post however many channels ("Scheduled 3" for one post). A
  // sent reminder stays out on purpose: its nudge already fired.
  const scheduledBadgeTotal = scheduledCounts?.waitingPosts ?? 0
  const failedBadgeTotal = scheduledCounts?.failedPosts ?? 0
  // "@handle" when the account filter is what can hide the posts.
  const filteredAccountLabel = useMemo(() => {
    if (!filterConnectionId) return null
    const account = connectors.find((c) => c.id === filterConnectionId)
    return account?.platform_username ? accountLabel(account) : null
  }, [filterConnectionId, connectors])

  const toolbarProps = {
    queryParam,
    onQueryChange: setQueryParam,
    dateFrom,
    dateTo,
    onDateChange: setDateRange,
    isRefetching,
    density,
    onDensityChange: setDensity,
  }
  const tabCounts = { scheduledBadgeTotal, failedBadgeTotal }

  return { ...filters, ...feed, ...deepLinks, density, toolbarProps, tabCounts,
    filteredAccountLabel, canRemoveAll, isRemoveAllOpen: isRemoveAllOpen && canRemoveAll, setIsRemoveAllOpen, isRemovingAll, handleRemoveAll };
}
