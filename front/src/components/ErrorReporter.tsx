"use client";

import analytics from "@/lib/analytics";
import { Component, useEffect, type ReactNode } from "react";

import { useCrashText } from "@/lib/i18n/crashText";
import { recoverIfStaleBundle } from "@/lib/staleBundle";
import { scrubSensitiveUrl } from "@/lib/scrubSensitiveUrl";
import { watchLostStylesheets } from "@/lib/stylesheetRetry";
import { isLimitError, isSessionRefusal } from "@/services/api";

// Deduplicate console.error reports within a short window
const recentConsoleErrors = new Set<string>();
// Recent error messages reported by the React error boundary. The console.error
// interceptor checks each entry as a substring against the joined args message
// so React's wrapper text ("The above error occurred in...", "Uncaught [Error]: …")
// doesn't bypass dedup just because it doesn't start with the raw message.
const recentBoundaryMessages = new Set<string>();

// A stack overflow leaves no usable JS stack on WebKit — product analytics receives the
// RangeError with `frames: []`, which is the one exception class we can't act
// on from the dashboard. Report the raw stack string plus the state of the DOM
// at the moment it blew, so an occurrence tells us who actually recursed and
// whether the page was being auto-translated at the time. Once per page load.
let stackOverflowReported = false;

/** The start of a console.error React itself writes: a dev warning, not a failure. */
const REACT_WARNING_PREFIX = /^\s*(Warning: |ReactDOM\.|Download the React DevTools)/;

/**
 * Send something to product analytics even if the SDK hasn't initialised yet.
 *
 * `analytics.init()` is deferred to requestIdleCallback with a 2s fallback
 * (providers/AnalyticsProvider.tsx), and the analytics library DROPS any capture made before
 * `__loaded` — it just logs an "uninitialized" warning. That window is precisely
 * where load-time failures live: hydration crashes, chunk-load errors after a
 * deploy, the first API call of the session. The head shim in app/layout.tsx
 * buffers *uncaught* window errors, but a React ErrorBoundary catch and anything
 * routed through the console.error interceptor are not uncaught, so they landed
 * in neither channel and were thrown away.
 *
 * One delayed retry covers the init window; after that the SDK is loaded and the
 * immediate path is taken. If product analytics never loads at all (blocked by an
 * ad-blocker) both attempts no-op, which is the same outcome as before.
 */
function capturePH(send: () => void): void {
  if (analytics.__loaded) {
    send();
    return;
  }
  setTimeout(() => {
    if (analytics.__loaded) send();
  }, 5000);
}

function reportStackOverflow(error: unknown, event: ErrorEvent) {
  if (stackOverflowReported) return;
  stackOverflowReported = true;

  const html = document.documentElement;
  const props = {
    source: "frontend",
    page_url: scrubSensitiveUrl(window.location.pathname),
    raw_stack:
      (error instanceof Error ? error.stack : undefined)?.slice(0, 4000) ??
      null,
    error_filename: event.filename || null,
    error_lineno: event.lineno || null,
    // Google Translate wraps every translated text run in
    // <font style="vertical-align: inherit"> and tags <html>.
    translate_font_count: document.querySelectorAll(
      'font[style*="vertical-align"]',
    ).length,
    html_class: html.className.slice(0, 200),
    html_lang: html.lang,
    dom_node_count: document.getElementsByTagName("*").length,
  };

  // analytics.init() is deferred to requestIdleCallback, so the overflow can beat
  // it. capturePH's delayed retry covers that window.
  capturePH(() => analytics.capture("frontend_stack_overflow", props));
}

function ErrorListeners() {
  useEffect(() => {
    const unwatchStylesheets = watchLostStylesheets();
    const onError = (event: ErrorEvent) => {
      try {
        const error = event.error;
        const message =
          (error instanceof Error ? error.message : "") || event.message || "";
        // A chunk that 404s means this tab is running code from a previous
        // deploy. Reload before the stale bundle also starts mis-reading API
        // responses whose shape moved in the same release — that sequence broke
        // a real /settings/subscription session, four minutes
        // after its chunk failed. Guarded against loops in staleBundle.ts.
        if (recoverIfStaleBundle(error ?? message)) return;
        if (/maximum call stack|too much recursion|stack overflow/i.test(message)) {
          reportStackOverflow(error, event);
        }
      } catch {
        // Never throw from error reporter
      }
    };
    window.addEventListener("error", onError);

    // A failed dynamic import surfaces as a rejected promise, not an `error`
    // event, so the most common stale-chunk path would otherwise be missed.
    const onRejection = (event: PromiseRejectionEvent) => {
      try {
        recoverIfStaleBundle(event.reason);
      } catch {
        // Never throw from error reporter
      }
    };
    window.addEventListener("unhandledrejection", onRejection);

    // Intercept console.error to catch React/Next.js errors that product analytics SDK
    // doesn't capture automatically (only uncaught exceptions + unhandled rejections
    // are caught by capture_exceptions: true)
    const originalConsoleError = console.error;
    console.error = (...args: unknown[]) => {
      originalConsoleError.apply(console, args);
      try {
        const message = args
          .map((a) =>
            a instanceof Error
              ? a.message
              : typeof a === "string"
                ? a
                : JSON.stringify(a),
          )
          .join(" ");

        // Turbopack reports a dead chunk by *logging* it — the throw happens
        // inside its own runtime and is caught before it can become an
        // `error` event or an unhandled rejection, so neither listener above
        // ever sees it. That is how the only stale-bundle path we actually
        // observe in production (`handled: true`,
        // three retries in 800ms on a blog landing page) stayed unrecovered
        // while every other path self-healed. Same one-reload-per-cooldown
        // guard, so a genuinely broken build still falls through on the
        // second failure and gets reported instead of cycling the page.
        const errorArg = args.find((a) => a instanceof Error) as
          | Error
          | undefined;
        if (recoverIfStaleBundle(errorArg ?? message)) return;

        // A structured plan/credit limit refusal (an `ApiError` whose detail is
        // a limit code) is an expected business outcome: `services/api.ts`
        // already opened the global limit dialog and never captures a 4xx.
        // Call sites that `console.error(…, err)` before checking
        // `isLimitError(err)` must not re-report it as an exception. Only that
        // shape is skipped — every other ApiError (5xx, 400…) and every
        // non-ApiError still reaches Analytics. The refusal itself is measured
        // by its own events, not as an exception.
        if (errorArg && isLimitError(errorArg)) return;

        // A credentials 401 (the token itself refused) is judged by
        // AuthProvider's session re-check, not here: a dead session reloads
        // into sign-in, and a live one refused by a route is reported there as
        // "A live session was refused" (one per request shape). 2026-12-11,
        // all 4 `$exception`s of prod-watch's alarm (home/setup
        // 3x, mcp/approvals 1x) were one tab whose 30-day token expired at
        // 19:19:23Z — nginx shows its 401s from that second, /auth/me 401 then
        // the stored account's 200 on its reload. `email_not_verified` 401s
        // still reach product analytics as before.
        if (errorArg && isSessionRefusal(errorArg)) return;

        // Skip React's own dev warnings, by the prefix React writes them with.
        // Matched at the start only: anywhere, an error of ours that merely
        // quoted "Warning:" or "ReactDOM" in its text was dropped too.
        if (REACT_WARNING_PREFIX.test(message)) return;

        // Skip Next.js prefetch/navigation fallbacks. When an RSC payload
        // fetch fails (aborted Safari prefetch, stale build ID after a
        // deploy, auth redirect) Next.js logs this and silently falls back
        // to a full browser navigation — the user sees nothing. Not a real
        // error, just extremely noisy.
        if (
          message.includes("Failed to fetch RSC payload") ||
          message.includes("Falling back to browser navigation")
        ) {
          return;
        }

        // Deduplicate within 5s window — exact-key match for repeated
        // identical console.errors, plus substring match against recent
        // boundary errors so React's wrapped console.error after
        // componentDidCatch doesn't create a second issue.
        const key = message.slice(0, 200);
        if (recentConsoleErrors.has(key)) return;
        for (const boundaryMsg of recentBoundaryMessages) {
          if (boundaryMsg && message.includes(boundaryMsg)) return;
        }
        recentConsoleErrors.add(key);
        setTimeout(() => recentConsoleErrors.delete(key), 5000);

        const error = errorArg;

        // Non-error args — the label/prefix the caller passed alongside the
        // error ("Failed to load chunk …", "[product analytics]", etc.). On iOS Safari
        // the native fetch TypeError has no stack, so this label is often
        // the only signal of which subsystem actually failed.
        const consoleArgs = args
          .filter((a) => !(a instanceof Error))
          .map((a) => {
            if (typeof a === "string") return a;
            try {
              return JSON.stringify(a);
            } catch {
              return String(a);
            }
          })
          .join(" ")
          .slice(0, 500);

        const nav = typeof navigator !== "undefined" ? navigator : undefined;
        const connection = (
          nav as
            | (Navigator & { connection?: { effectiveType?: string } })
            | undefined
        )?.connection;

        const context = {
          source: "frontend",
          error_origin: "console.error",
          page_url: scrubSensitiveUrl(window.location.pathname),
          page_search: window.location.search,
          console_args: consoleArgs || undefined,
          error_name: error?.name,
          error_stack: error?.stack?.slice(0, 2000),
          online: nav?.onLine,
          connection_type: connection?.effectiveType,
          referrer: document.referrer || undefined,
        };

        if (error) {
          capturePH(() => analytics.captureException(error, context));
        } else {
          capturePH(() =>
            analytics.capture("$exception", {
              $exception_type: "ConsoleError",
              $exception_message: message.slice(0, 2000),
              $exception_source: "frontend",
              ...context,
            }),
          );
        }
      } catch {
        // Never throw from error reporter
      }
    };

    return () => {
      unwatchStylesheets();
      window.removeEventListener("error", onError);
      window.removeEventListener("unhandledrejection", onRejection);
      console.error = originalConsoleError;
    };
  }, []);

  return null;
}

// React Error Boundary to catch render-phase errors
interface ErrorBoundaryState {
  hasError: boolean;
}

function CrashScreen({ onRefresh }: { onRefresh: () => void }) {
  const crash = useCrashText();
  return (
    <div className="flex items-center justify-center min-h-[200px] p-8">
      <div className="text-center">
        <p className="text-lg font-semibold text-foreground mb-2">
          {crash.formatMessage({ id: "error.boundary.title", defaultMessage: "Something went wrong" })}
        </p>
        <p className="text-sm text-muted-foreground mb-4">
          {crash.formatMessage({
            id: "error.reporter.body",
            defaultMessage: "An unexpected error occurred. Please try refreshing the page.",
          })}
        </p>
        <button onClick={onRefresh} className="px-4 py-2 rounded-lg bg-primary text-primary-foreground text-sm">
          {crash.formatMessage({ id: "error.reporter.refresh", defaultMessage: "Refresh Page" })}
        </button>
      </div>
    </div>
  );
}

class ErrorBoundary extends Component<
  { children: ReactNode },
  ErrorBoundaryState
> {
  constructor(props: { children: ReactNode }) {
    super(props);
    this.state = { hasError: false };
  }

  static getDerivedStateFromError(): ErrorBoundaryState {
    return { hasError: true };
  }

  componentDidCatch(error: Error) {
    // A lazily-imported component whose chunk died with the deploy crashes in
    // render, so it lands here rather than on either window listener. Showing
    // "Something went wrong" and waiting for the user to press Refresh is the
    // wrong answer when one reload provably fixes it — most of these arrive on
    // organic landing pages, where the user just bounces instead.
    if (recoverIfStaleBundle(error)) return;

    // React always logs render errors via console.error AFTER the boundary's
    // componentDidCatch fires. Without this, the same crash would be reported
    // twice — once as "react_error_boundary" and once as "ConsoleError".
    // React wraps the message ("The above error occurred in…", "Uncaught
    // [Error]: …") so an exact-key match in the interceptor isn't reliable;
    // we record the raw message and the interceptor does a substring check.
    const message = (error.message ?? "").slice(0, 200);
    if (message) {
      recentBoundaryMessages.add(message);
      setTimeout(() => recentBoundaryMessages.delete(message), 5000);
    }

    // A hydration/render crash on first paint is the most likely error of all to
    // beat analytics.init() — and it shows the user the fallback below, so losing
    // it means a visibly broken page reported by nobody.
    capturePH(() =>
      analytics.captureException(error, {
        source: "frontend",
        error_origin: "react_error_boundary",
        page_url: scrubSensitiveUrl(window.location.pathname),
        page_search: window.location.search,
      }),
    );
  }

  render() {
    if (this.state.hasError) {
      return (
        <CrashScreen
          onRefresh={() => {
            this.setState({ hasError: false });
            window.location.reload();
          }}
        />
      );
    }
    return this.props.children;
  }
}

export function ErrorReporter({ children }: { children?: ReactNode }) {
  if (children) {
    return (
      <ErrorBoundary>
        <ErrorListeners />
        {children}
      </ErrorBoundary>
    );
  }
  return <ErrorListeners />;
}
