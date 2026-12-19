"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useAuth } from "@/hooks/useAuth";
import { EMPTY_PUBLISH_TASK_VALUE, PublishTaskContext, type PublishTaskContextType } from "./post/publishing/publishingContext";
import { forgetPublishBatches } from "./post/publishing/publishingPersistence";
import { usePublishingController } from "./post/publishing/usePublishingController";
import { PublishingDialogs } from "@/components/providers/lazyRootDialogs";
import { useOpenedOnce } from "@/hooks/useOpenedOnce";

export { usePublishTask, PUBLISH_BATCH_FINISHED_EVENT } from "./post/publishing/publishingContext";

interface PublishingSnapshot {
  userId: string | null;
  value: PublishTaskContextType;
}

export function PublishTaskProvider({ children }: { children: React.ReactNode }) {
  const { user, isLoading } = useAuth();
  const userId = user?.id ?? null;
  const [snapshot, setSnapshot] = useState<PublishingSnapshot | null>(null);
  const publishSnapshot = useCallback((next: PublishingSnapshot) => setSnapshot(next), []);
  const previousUserRef = useRef<string | null>(null);
  useEffect(() => {
    if (isLoading) return;
    const previous = previousUserRef.current;
    previousUserRef.current = userId;
    if (previous && previous !== userId) forgetPublishBatches(previous);
  }, [isLoading, userId]);

  // Keep arbitrary application descendants mounted. Only the publishing
  // controller/dialog sidecar gets a new lifetime when its owner changes.
  const value = snapshot?.userId === userId ? snapshot.value : EMPTY_PUBLISH_TASK_VALUE;
  return <PublishTaskContext.Provider value={value}>
    {children}
    <UserPublishingController key={userId ?? "signed-out"} userId={userId} publishSnapshot={publishSnapshot} />
  </PublishTaskContext.Provider>;
}

function UserPublishingController({ userId, publishSnapshot }: {
  userId: string | null;
  publishSnapshot: (snapshot: PublishingSnapshot) => void;
}) {
  const controller = usePublishingController();
  const value = controller.value;
  // A memoized controller value makes this a bounded context publication,
  // before paint. No application descendants live under the keyed component.
  useLayoutEffect(() => { publishSnapshot({ userId, value }); }, [publishSnapshot, userId, value]);
  // The dialogs (and the failed-publishes button) load once there is something
  // to show: most pages never publish (lazyRootDialogs).
  const shown = useOpenedOnce(controller.resultsOpen || controller.failuresOpen || controller.failureCount > 0);
  return shown ? <PublishingDialogs controller={controller} /> : null;
}
