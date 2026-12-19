"use client";

import { MotionConfig } from "framer-motion";

/**
 * Honour the operating system's "reduce motion" setting, app-wide.
 *
 * 23 files import framer-motion — mostly `initial={{ opacity: 0, y: … }}`
 * viewport reveals — and nothing respected `prefers-reduced-motion` before this:
 * only `.spark-border` opts in, via a media
 * query in globals.css. Everything animated in JS ignored the preference
 * entirely, which is an accessibility gap on its own.
 *
 * `reducedMotion="user"` makes framer-motion read the media query and reduce
 * transform/layout animations while keeping opacity ones, which is the
 * behaviour the setting actually asks for.
 *
 * A useful side effect: Playwright's `reducedMotion: "reduce"` sets exactly that
 * media query, so the browser suite stops racing elements that exist at
 * `opacity: 0` mid-flight — visible to a `toBeVisible()` assertion, in the wrong
 * position for a click.
 */
export function MotionProvider({ children }: { children: React.ReactNode }) {
  return <MotionConfig reducedMotion="user">{children}</MotionConfig>;
}
