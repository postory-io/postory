"use client";
import { useState } from "react";
import { useIntl } from "react-intl";
import { toast } from "sonner";
import { useOptionalCalendarGate } from "@/contexts/CalendarGateContext";
import { apiErrorText } from "@/lib/apiErrorText";
import { duplicatePost } from "@/services/posts";
import type { CalendarPostItem } from "@/types/calendar";
import { useCalendarCards } from "../calendarCardsContext";

const NEVER_BLOCK = () => false;

/** A card's Duplicate (the menu's and the peek's): a new draft, opened in the composer. */
export function useDuplicatePost(
  item: CalendarPostItem,
  { onDuplicate, refresh, onDone }: { onDuplicate?: (newPostId: string) => void; refresh: () => void; onDone?: () => void },
) {
  const intl = useIntl();
  const blockDraft = useOptionalCalendarGate()?.blockDraft ?? NEVER_BLOCK;
  const { openPostById } = useCalendarCards();
  const [busy, setBusy] = useState(false);

  const duplicate = async () => {
    if (busy || blockDraft()) return;
    setBusy(true);
    try {
      const draft = await duplicatePost(item.postId);
      toast.success(intl.formatMessage({ id: "calendar.post_actions.duplicated", defaultMessage: "Duplicated to a new draft" }));
      onDone?.();
      refresh();
      (onDuplicate ?? openPostById)?.(draft.id);
    } catch (err) {
      toast.error(intl.formatMessage({ id: "calendar.post_actions.duplicate_failed", defaultMessage: "Couldn't duplicate post" }), {
        description: apiErrorText(err, intl),
      });
    } finally {
      setBusy(false);
    }
  };

  return { busy, duplicate };
}
