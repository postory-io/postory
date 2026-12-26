"use client";

import { useEffect } from "react";
import analytics from "@/lib/analytics";
import { useIntl } from "react-intl";

import { isStaleBundleError, recoverIfStaleBundle } from "@/lib/staleBundle";

// Route-segment error boundary. Fires when an error escapes a Server Component
// or Client Component in this segment without being caught lower down. The
// onRequestError hook in instrumentation.ts captures server-side throws first;
// this captures the user-facing fallback so we know what they saw.

export default function RouteError({
  error,
  retry: fetchAgain,
}: {
  error: Error & { digest?: string };
  retry: () => void;
}) {
  const intl = useIntl();
  useEffect(() => {
    try {
      // A lazily-imported chunk that died with the deploy 404s *while this
      // segment renders*, so the App Router segment boundary catches it before
      // ErrorReporter's class boundary in layout.tsx — where the identical
      // guard already sits, one level above us, and is therefore never reached.
      // Every stale-bundle occurrence we actually observe in production arrives
      // here and not there (`error_origin: "app_error_boundary"`, product analytics issue,
      // mobile Chrome on an organic landing page). Showing
      // "Something went wrong" and waiting for the user is the wrong answer
      // when one reload provably fixes it.
      if (recoverIfStaleBundle(error)) return;

      analytics.captureException(error, {
        source: "frontend",
        error_origin: "app_error_boundary",
        digest: error.digest,
        page_url: typeof window !== "undefined" ? window.location.pathname : undefined,
      });
    } catch {
      // never throw from the boundary
    }
  }, [error]);

  // Next's `retry` asks the server for the segment again and renders it; `reset`
  // only renders again what the browser holds, and a page whose load the network
  // cut is held as that failure. A dead chunk is gone for this whole document, so
  // only a reload brings the current one.
  const retry = () => {
    if (isStaleBundleError(error)) {
      window.location.reload();
      return;
    }
    fetchAgain();
  };

  // The chassis' quiet panel: a mono label, the display face, one square
  // lime button. Works on the public frame and inside the app shell alike.
  return (
    <div className="flex min-h-[60vh] items-center justify-center p-8">
      <div className="w-full max-w-md rounded-2xl border border-[color:var(--line2)] bg-[color:var(--panel)] p-8 text-left">
        <p className="text-[11px] text-[color:var(--spot-text)]">
          {intl.formatMessage({ id: "error.boundary.label", defaultMessage: "Error" })}
        </p>
        <p className="mt-3 font-display text-2xl font-title tracking-[-.03em] text-foreground">
          {intl.formatMessage({ id: "error.boundary.title", defaultMessage: "Something went wrong" })}
        </p>
        <p className="mt-2 mb-6 text-sm text-muted-foreground">
          {intl.formatMessage({ id: "auth.unexpected_error", defaultMessage: "An unexpected error occurred. Please try again." })}
        </p>
        <button
          onClick={retry}
          className="rounded-xl border border-spot bg-spot px-5 py-3 text-xs text-spot-ink transition-colors hover:border-foreground hover:bg-foreground hover:text-background focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-spot-text"
        >
          {intl.formatMessage({ id: "error.boundary.retry", defaultMessage: "Try again" })}
        </button>
      </div>
    </div>
  );
}
