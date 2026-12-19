"use client";

import { CircleAlert } from "lucide-react";
import { useEffect } from "react";
import { useIntl } from "react-intl";
import { Button } from "@/components/ui/button";
import { PublishBatchResultsDialog, PublishFailuresDialog } from "@/components/providers/lazyRootDialogs";
import { useOpenedOnce } from "@/hooks/useOpenedOnce";
import type { usePublishingController } from "./usePublishingController";

/**
 * The failed-publishes button and the publish dialogs. The button is in the
 * core stylesheet; each dialog (with app-utilities.css, lazyRootDialogs) loads
 * on its first open, so a public page with a failed publish blocks on no full
 * sheet until the user opens one.
 */
/** The <html> property a chat transcript reserves at its end for the failed-publishes button. */
export const PUBLISH_FAILURES_RESERVE = "--publish-failures-reserve";

export function PublishingDialogs({ controller }: { controller: ReturnType<typeof usePublishingController> }) {
  const intl = useIntl();
  const { resultsOpen, setResultsOpen, batchResult, retryFailed, failureCount,
    failuresOpen, setFailuresOpen, failureGroups, retryingPostId, retryFailureGroup, dismissFailures } = controller;
  const resultsShown = useOpenedOnce(resultsOpen);
  const failuresShown = useOpenedOnce(failuresOpen);
  // While the button shows, a chat's transcript ends with this much room, so the button above
  // its composer never hides the last line.
  useEffect(() => {
    if (failureCount <= 0) return;
    const root = document.documentElement;
    root.style.setProperty(PUBLISH_FAILURES_RESERVE, "48px");
    return () => { root.style.removeProperty(PUBLISH_FAILURES_RESERVE); };
  }, [failureCount]);
  return <>
      {resultsShown && <PublishBatchResultsDialog
        open={resultsOpen}
        onOpenChange={setResultsOpen}
        results={batchResult?.results ?? []}
        onRetryFailed={retryFailed}
      />}
      {failureCount > 0 && (
        <Button
          data-testid="publish-failures-button"
          variant="danger"
          size="sm"
          // z-50, not z-40: AppSidebar is `fixed left-0 top-0 z-50` (the rail)
          // and opaque, so at z-40 this button was painted *behind* it on every
          // desktop viewport — invisible and unclickable, which silently removed
          // the only recovery path for a failed publish. At z-50 it wins on DOM
          // order (it renders after `children`) while still losing to Radix
          // dialogs, which portal to the end of <body>. From md up, where the
          // app's rail shows, it sits past the 92px rail (RAIL_WIDTH_CLASS), not
          // over it: at left-4 it covered the rail's avatar / account menu.
          // It mounts on every page (root layout), so a page
          // with no rail keeps left-4. Above a docked chat composer (--toast-reserve, useToastReserve):
          // on a phone it covered the quick actions.
          className="fixed bottom-[calc(1rem+var(--cookie-banner-reserve,0px)+var(--toast-reserve,0px))] left-4 md:[html:has([data-testid=app-sidebar])_&]:left-[calc(92px+1rem)] z-50 shadow-float"
          onClick={() => setFailuresOpen(true)}
        >
          <CircleAlert />
          {intl.formatMessage(
            {
              id: "publish_failures.button",
              defaultMessage: "{count, plural, one {# failed publish} other {# failed publishes}}",
            },
            { count: failureCount },
          )}
        </Button>
      )}
      {failuresShown && <PublishFailuresDialog
        open={failuresOpen}
        onOpenChange={setFailuresOpen}
        groups={failureGroups}
        retryingPostId={retryingPostId}
        onRetry={(group) => { void retryFailureGroup(group); }}
        onDismiss={(group) => { void dismissFailures(group.post_id); }}
        onDismissAll={() => { void dismissFailures(); }}
      />}
  </>;
}
