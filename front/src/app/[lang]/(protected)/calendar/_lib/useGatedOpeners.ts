// front/src/app/[lang]/(protected)/calendar/_lib/useGatedOpeners.ts
"use client";
// Gated wrappers for the "open an editing surface" triggers (group A). Used in
// place of the raw open functions wherever a write affordance is offered, so a
// locked user gets the upgrade dialog instead of the composer opening.
import { useCallback, useState } from "react";

import type { AddPostSlot } from "@/components/calendar/addPostSlot";
import type { CalendarPostItem } from "@/types/calendar";
import type { CalendarPostComposerState } from "./useCalendarPostComposer";

interface Args {
  blockDraft: () => boolean;
  /** View mode: no channel can be connected, and a draft needs none. */
  draftsOnly: boolean;
  hasConnectors: boolean;
  connectorsLoading: boolean;
  /** The accounts' read failed: an empty list says nothing about them. */
  connectorsError: boolean;
  refreshConnectors: () => Promise<unknown>;
  composer: CalendarPostComposerState;
}

export function useGatedOpeners({
  blockDraft,
  draftsOnly,
  hasConnectors,
  connectorsLoading,
  connectorsError,
  refreshConnectors,
  composer,
}: Args) {
  // Connect-account gate: subscribed users with no connected account get the
  // connect modal the moment they try a write action (mirrors profile audit).
  // Locked users hit the upgrade dialog first via blockDraft(), so this only
  // fires once they're past that. There's no auto-open — the calendar stays
  // viewable and only prompts on action.
  const [connectModalOpen, setConnectModalOpen] = useState(false);
  const requireConnectedAccount = useCallback((): boolean => {
    if (hasConnectors || draftsOnly) return false;
    // `connectors` starts empty and only fills after a fetch, so an empty list
    // during the load means "not known yet", NOT "no accounts". Popping the
    // connect modal there tells a user who HAS accounts to go connect one —
    // the big empty state avoids this by rendering only once the fetch settles,
    // but the toolbar controls are live from first paint. Same rule the sibling
    // guard already follows: `blockDraft()` does not block while usage loads.
    if (connectorsLoading) return false;
    // A failed read knows as little: the composer opens and fills in once this
    // read lands, as it does over the first load.
    if (connectorsError) {
      void refreshConnectors();
      return false;
    }
    setConnectModalOpen(true);
    return true;
  }, [hasConnectors, draftsOnly, connectorsLoading, connectorsError, refreshConnectors]);

  const gatedComposePost = useCallback(
    (date?: string, time?: string | null, slot?: AddPostSlot) => {
      if (blockDraft()) return;
      if (requireConnectedAccount()) return;
      composer.openComposePost(date, time, slot);
    },
    [blockDraft, requireConnectedAccount, composer]
  );
  const gatedEditPost = useCallback(
    (item: CalendarPostItem) => {
      if (blockDraft()) return;
      void composer.openEditPost(item);
    },
    [blockDraft, composer]
  );
  const gatedEditPostById = useCallback(
    (...args: Parameters<typeof composer.openEditPostById>) => {
      if (blockDraft()) return;
      void composer.openEditPostById(...args);
    },
    [blockDraft, composer]
  );
  return {
    connectModalOpen,
    setConnectModalOpen,
    gatedComposePost,
    gatedEditPost,
    gatedEditPostById,
  };
}
