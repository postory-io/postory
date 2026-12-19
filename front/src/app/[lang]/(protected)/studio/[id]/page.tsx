"use client";

import { CreditReturnScope } from "@/components/billing/CreditReturnScope";
import { HistoryProvider } from "@/contexts/HistoryContext";
import { StudioProjectView } from "./StudioProjectView";
import { useStudioProject } from "./useStudioProject";

/** Studio adds its posts workspace to the shared chat session state machine. */
export default function StudioProjectPage() {
  return (
    <HistoryProvider>
      <PostDetailPage />
    </HistoryProvider>
  );
}

/**
 * Kept as the existing integration entry point. A credit purchase opened in the
 * chat returns here, where it is confirmed, so the user can send again at once.
 */
export function PostDetailPage() {
  const controller = useStudioProject();
  return (
    <CreditReturnScope path={`/studio/${encodeURIComponent(controller.sessionId)}`}>
      <StudioProjectView controller={controller} />
    </CreditReturnScope>
  );
}
