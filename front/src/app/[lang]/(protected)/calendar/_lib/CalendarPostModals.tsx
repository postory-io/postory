"use client";
import { Loader2 } from "lucide-react";
import { CreatePostModal } from "@/components/post/CreatePostModal";
import { SelectPostModal } from "@/components/calendar/SelectPostModal";
import type { ConnectorResponse } from "@/types/connector";
import type { CalendarPostComposerState } from "./useCalendarPostComposer";

interface CalendarPostModalsProps {
  composer: CalendarPostComposerState;
  connectors: ConnectorResponse[];
  /** Called after a post is created/scheduled/edited so the timeline reloads. */
  onChanged: () => void;
}

/**
 * Renders the calendar's shared post compose + edit modals (and the
 * load-while-fetching spinner), driven by useCalendarPostComposer. Mounted once
 * at the calendar page level so every surface (calendar views, FAB) opens the
 * same modals.
 */
export function CalendarPostModals({
  composer,
  connectors,
  onChanged,
}: CalendarPostModalsProps) {
  const {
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
    openPickExistingPost,
    openEditPostById,
    selectExistingPost,
    setComposeOpen,
    setPickerOpen,
    setEditOpen,
  } = composer;

  return (
    <>
      {loadingDetail && (
        <div className="fixed inset-0 z-40 flex items-center justify-center bg-background/60">
          <Loader2 className="size-6 animate-spin text-muted-foreground" />
        </div>
      )}

      {/* New-post compose modal.
          The right "Publish & timeline" panel (Event date + optional schedule config) is always available.
          initialScheduledAt pre-fills a primary schedule row (for convenience in slot/task flows)
          *and* the event date. Post primary account selection and pure-draft + event date save
          remain independent (user can uncheck the seeded schedule row without losing the chosen
          account or the event pill). */}
      <CreatePostModal
        assistantCaller="calendar"
        open={composeOpen}
        onOpenChange={setComposeOpen}
        connectors={connectors}
        filterConnectionId={composeConnectionId}
        onPostCreated={onChanged}
        initialScheduledAt={composeScheduledAt ?? undefined}
        onScheduledChange={onChanged}
        onPickExistingPost={openPickExistingPost}
        onOpenPost={(postId) => { void openEditPostById(postId); }}
      />

      {/* Pick-an-existing-post drawer (opened from the compose modal). */}
      <SelectPostModal
        open={pickerOpen}
        onOpenChange={setPickerOpen}
        connectors={connectors}
        defaultConnectionId={composeConnectionId}
        onSelect={selectExistingPost}
      />

      {/* Edit modal for existing post cards — unified modal in edit mode.
          initialActiveConnectionId focuses the composer on the clicked card's
          account (multi-account posts render one card per target). */}
      {detailPost && (
        <CreatePostModal
          assistantCaller="calendar"
          open={editOpen}
          onOpenChange={setEditOpen}
          connectors={connectors}
          filterConnectionId={detailPost.socialConnectionId}
          initialActiveConnectionId={detailConnectionId ?? undefined}
          onPostCreated={onChanged}
          initialPost={detailPost}
          initialScheduledPosts={detailRows}
          initialScheduledAt={detailScheduledAt ?? undefined}
          initialPublishNow={detailPublishNow}
          onScheduledChange={onChanged}
        />
      )}
    </>
  );
}
