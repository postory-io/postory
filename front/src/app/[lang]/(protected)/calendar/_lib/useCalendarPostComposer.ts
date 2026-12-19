"use client";
import { useCallback, useRef, useState } from "react";
import type { AddPostSlot } from "@/components/calendar/addPostSlot";
import { getPost } from "@/services/posts";
import { listScheduledPosts } from "@/services/scheduled-posts";
import type { Post } from "@/types/post";
import type { ScheduledPost } from "@/types/scheduled-post";
import type { CalendarPostItem } from "@/types/calendar";
import { takePublishIntent } from "@/components/calendar/cards/publishIntent";

export interface CalendarPostComposerState {
  // compose (new post)
  composeOpen: boolean;
  composeScheduledAt: string | null;
  composeConnectionId: string | null;
  // pick-existing-post drawer
  pickerOpen: boolean;
  // edit (existing post)
  editOpen: boolean;
  detailPost: Post | null;
  detailRows: ScheduledPost[];
  /** Slot (ISO) to seed the edit modal's schedule when picked from the picker. */
  detailScheduledAt: string | null;
  /** Account of the clicked card, so the edit composer opens focused on it. */
  detailConnectionId: string | null;
  /** The card's "Publish — choose accounts" opened it: its accounts start under Publish now. */
  detailPublishNow: boolean;
  loadingDetail: boolean;
  // actions
  /** `slot` (a free posting slot): its exact instant, and its sole account preselected. */
  openComposePost: (date?: string, time?: string | null, slot?: AddPostSlot) => void;
  openEditPost: (item: CalendarPostItem) => Promise<void>;
  /** Open the edit modal for a post by id (e.g. a freshly duplicated draft). */
  openEditPostById: (
    postId: string,
    opts?: { scheduledAt?: string | null; connectionId?: string | null },
  ) => Promise<void>;
  /** From the compose modal header "Pick existing": swap to the pick-an-existing-post drawer. */
  openPickExistingPost: () => void;
  /** Picker selection: load the chosen post into the schedule (edit) modal. */
  selectExistingPost: (postId: string) => Promise<void>;
  setComposeOpen: (open: boolean) => void;
  setPickerOpen: (open: boolean) => void;
  setEditOpen: (open: boolean) => void;
}

// Local ISO datetime from a slot's date + (optional) time. No time → noon, a
// sane visible default the schedule section can override.
function slotToIso(date: string, time: string | null): string {
  const [y, m, d] = date.split("-").map(Number);
  const [hh, mm] = (time ?? "12:00").split(":").map(Number);
  return new Date(y, m - 1, d, hh, mm).toISOString();
}

/**
 * Page-level post compose/edit state for the calendar. Lifted out of CalendarViews so
 * the calendar views and the floating "+" FAB open the same compose/edit modals. Mirrors the
 * useCalendarDrawerState (to-do) pattern. The actual modals are rendered by
 * <CalendarPostModals>.
 */
export function useCalendarPostComposer(args: {
  filterConnectionId: string | null;
}): CalendarPostComposerState {
  const [composeOpen, setComposeOpenRaw] = useState(false);
  const [composeScheduledAt, setComposeScheduledAt] = useState<string | null>(null);
  // A free slot's one account, for this open only: the composer preselects it
  // through the prop it already takes (`filterConnectionId`), else the filter's.
  const [slotConnectionId, setSlotConnectionId] = useState<string | null>(null);
  const composeConnectionId = slotConnectionId ?? args.filterConnectionId;

  const [pickerOpen, setPickerOpenRaw] = useState(false);
  // Slot carried from "+ Schedule" through the picker into the edit modal, so a
  // picked draft seeds the originally-clicked date/time. A ref (not state) keeps
  // it stable across the compose→picker→select handoff without extra renders.
  const pickerScheduledAtRef = useRef<string | null>(null);
  // And the slot's one account: the picked post opens focused on it.
  const pickerConnectionIdRef = useRef<string | null>(null);

  const [detailPost, setDetailPost] = useState<Post | null>(null);
  const [detailRows, setDetailRows] = useState<ScheduledPost[]>([]);
  const [detailScheduledAt, setDetailScheduledAt] = useState<string | null>(null);
  const [detailConnectionId, setDetailConnectionId] = useState<string | null>(null);
  const [detailPublishNow, setDetailPublishNow] = useState(false);
  const [editOpen, setEditOpenRaw] = useState(false);
  const [loadingDetail, setLoadingDetail] = useState(false);

  const openComposePost = useCallback((date?: string, time?: string | null, slot?: AddPostSlot) => {
    setComposeScheduledAt(slot ? slot.at : date ? slotToIso(date, time ?? null) : null);
    setSlotConnectionId(slot?.connectionIds.length === 1 ? slot.connectionIds[0] : null);
    setComposeOpenRaw(true);
  }, []);

  const openEditPostById = useCallback(
    async (
      postId: string,
      opts?: { scheduledAt?: string | null; connectionId?: string | null },
    ) => {
      // Close the create modal + picker defensively (rapid-click race) before editing.
      setComposeOpenRaw(false);
      setPickerOpenRaw(false);
      const publishNow = takePublishIntent(postId);
      setLoadingDetail(true);
      try {
        const [post, siblings] = await Promise.all([
          getPost(postId),
          // Filter to this post's rows server-side: a global fetch is capped
          // (default 100 / max 500) and ordered by time, so a heavy user's own
          // rows could fall outside the window and vanish from the edit modal.
          listScheduledPosts({ postId }),
        ]);
        const rows = siblings.scheduledPosts.filter((sp) => sp.postId === postId);
        setDetailPost(post);
        setDetailRows(rows);
        // Seed the schedule slot only when the caller supplied one (picker flow).
        // This will cause CreatePostModal to pre-check a schedule row (strong time intent),
        // but the post account + event date for a pure draft save are independent.
        // Existing rows still win — CreatePostModal won't clobber a loaded row.
        setDetailScheduledAt(opts?.scheduledAt ?? null);
        // Focus the composer on the clicked card's account (multi-account posts
        // render one card per target). Absent for picker/duplicate flows.
        setDetailConnectionId(opts?.connectionId ?? null);
        setDetailPublishNow(publishNow);
        setEditOpenRaw(true);
      } catch (err) {
        console.error("Failed to load post for editing:", err);
      } finally {
        setLoadingDetail(false);
      }
    },
    [],
  );

  // From the compose modal's "Pick existing post" button: remember the clicked
  // slot, close the composer, and open the picker drawer.
  const openPickExistingPost = useCallback(() => {
    pickerScheduledAtRef.current = composeScheduledAt;
    pickerConnectionIdRef.current = slotConnectionId;
    setComposeOpenRaw(false);
    setComposeScheduledAt(null);
    setSlotConnectionId(null);
    setPickerOpenRaw(true);
  }, [composeScheduledAt, slotConnectionId]);

  // Picker selection: load the chosen post into the schedule (edit) modal,
  // seeding the slot remembered when the picker was opened.
  const selectExistingPost = useCallback(
    async (postId: string) => {
      setPickerOpenRaw(false);
      await openEditPostById(postId, {
        scheduledAt: pickerScheduledAtRef.current,
        connectionId: pickerConnectionIdRef.current,
      });
    },
    [openEditPostById],
  );

  const openEditPost = useCallback(
    // `|| null`: unscheduled draft cards carry "" for socialConnectionId.
    (item: CalendarPostItem) =>
      openEditPostById(item.postId, { connectionId: item.socialConnectionId || null }),
    [openEditPostById],
  );

  const setComposeOpen = useCallback((open: boolean) => {
    setComposeOpenRaw(open);
    if (!open) {
      setComposeScheduledAt(null);
      setSlotConnectionId(null);
    }
  }, []);

  const setPickerOpen = useCallback((open: boolean) => {
    setPickerOpenRaw(open);
    if (!open) {
      pickerScheduledAtRef.current = null;
      pickerConnectionIdRef.current = null;
    }
  }, []);

  const setEditOpen = useCallback((open: boolean) => {
    setEditOpenRaw(open);
    if (!open) {
      setDetailPost(null);
      setDetailRows([]);
      setDetailScheduledAt(null);
      setDetailConnectionId(null);
      setDetailPublishNow(false);
    }
  }, []);

  return {
    composeOpen,
    composeScheduledAt,
    composeConnectionId,
    pickerOpen,
    editOpen,
    detailPost,
    detailRows,
    detailScheduledAt,
    detailConnectionId,
    detailPublishNow,
    loadingDetail,
    openComposePost,
    openEditPost,
    openEditPostById,
    openPickExistingPost,
    selectExistingPost,
    setComposeOpen,
    setPickerOpen,
    setEditOpen,
  };
}
