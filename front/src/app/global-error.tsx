"use client";

import { useEffect } from "react";
import analytics from "@/lib/analytics";

import { useCrashText } from "@/lib/i18n/crashText";
import { recoverIfStaleBundle } from "@/lib/staleBundle";

// The root layout (and the stylesheet it imports) is replaced here, so this
// boundary brings the theme itself: every colour below is a globals.css token.
import "./globals.css";

// Root-level error boundary. Fires when an error escapes the root layout
// (e.g. provider crash, hydration error not caught by a child error.tsx).
// Must render its own <html> and <body> because it replaces the entire tree.

export default function GlobalError({
  error,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  const crash = useCrashText();
  useEffect(() => {
    try {
      // Same gap as app/error.tsx: a chunk the deploy removed can crash the
      // root layout itself, and this boundary replaces the whole tree — so
      // ErrorReporter's guard is not merely bypassed, its component is gone.
      // The Refresh button below already reloads; this makes the recovery
      // automatic instead of waiting for a user who usually just bounces.
      if (recoverIfStaleBundle(error)) return;

      analytics.captureException(error, {
        source: "frontend",
        error_origin: "app_global_error",
        digest: error.digest,
        page_url: typeof window !== "undefined" ? window.location.pathname : undefined,
      });
    } catch {
      // never throw from the boundary
    }
  }, [error]);

  // The look, inline: the ground, a rounded panel, one lime button.
  return (
    <html lang={crash.locale}>
      <body style={{ margin: 0, background: "var(--bg)", color: "var(--ink)" }}>
        <div
          style={{
            minHeight: "100vh",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            padding: "2rem",
            fontFamily: "system-ui, -apple-system, sans-serif",
          }}
        >
          <div
            style={{
              maxWidth: 480,
              width: "100%",
              padding: "2rem",
              border: "1px solid var(--line2)",
              borderRadius: 20,
              background: "var(--card, #fff)",
              boxShadow: "0 20px 48px -24px rgb(0 0 0 / 0.25)",
            }}
          >
            <h1
              style={{
                fontSize: "1.5rem",
                fontWeight: 700,
                letterSpacing: "-0.02em",
                margin: "0 0 0.5rem",
              }}
            >
              {crash.formatMessage({ id: "error.boundary.title", defaultMessage: "Something went wrong" })}
            </h1>
            <p style={{ color: "var(--dim)", margin: "0 0 1.5rem", lineHeight: 1.6 }}>
              {crash.formatMessage({ id: "error.global.body", defaultMessage: "We hit an unexpected error. Please refresh the page to continue." })}
            </p>
            <button
              onClick={() => window.location.reload()}
              style={{
                padding: "0.75rem 1.25rem",
                borderRadius: 10,
                border: "1px solid var(--spot)",
                background: "var(--spot)",
                color: "var(--spot-ink)",
                fontFamily: "inherit",
                fontSize: "0.875rem",
                fontWeight: 600,
                cursor: "pointer",
              }}
            >
              {crash.formatMessage({ id: "error.global.refresh", defaultMessage: "Refresh" })}
            </button>
          </div>
        </div>
      </body>
    </html>
  );
}
