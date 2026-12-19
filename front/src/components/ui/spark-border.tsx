"use client";

import { useEffect, useRef, useState } from "react";

import { cn } from "@/lib/utils";

/**
 * A spark that runs along the edges of its parent — an attention cue for the
 * cards we want the eye to land on (the deep-scan CTA, the locked-plan upsells).
 *
 * The parent must be `relative` and carry the rounded corners; this ring picks
 * them up via `border-radius: inherit` and overlays the parent's own border.
 *
 * Why a component and not a pseudo-element: the gradient has to ROTATE rather
 * than repaint. Animating the conic gradient's angle (via an @property custom
 * property) re-rasterizes the whole card every frame and pins the main thread —
 * measured at ~14x the paint cost, enough to visibly stall a laptop. Rotating a
 * pre-painted layer with `transform` runs on the compositor instead. That means
 * the gradient must live in a child of the masked element, which a pseudo-element
 * can't give us: the mask carves out the ring, so putting it on the rotating
 * layer would spin the ring itself.
 *
 * Exactly ONE beam layer, by design. The comet used to be a core plus a blurred
 * copy for its halo, but that layer is card-diagonal-sized and rasterized at
 * device scale, so the halo alone cost the page ~20fps while scrolling. The
 * bloom now lives in the gradient's colour stops, which the compositor gets for
 * free — see the notes on `.spark-border__beam` in globals.css.
 *
 * The orbit only runs while the card is on screen. That's not just about wasted
 * animation frames: the paused state also drops the beam's `will-change`, which
 * is what actually releases its GPU texture — a paused-but-promoted beam still
 * costs the compositor on every scrolled frame, so pausing without that does
 * close to nothing.
 *
 * `speed="slow"` is for large surfaces, where a fast orbit reads as frantic.
 */
export function SparkBorder({
  speed = "normal",
  className,
}: {
  speed?: "normal" | "slow";
  className?: string;
}) {
  const ref = useRef<HTMLSpanElement>(null);
  // Starts paused: it costs nothing to spin up once the observer reports the
  // card is visible, and the server-rendered markup matches this first render.
  const [inView, setInView] = useState(false);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const observer = new IntersectionObserver(([entry]) => setInView(entry.isIntersecting), {
      rootMargin: "100px",
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  return (
    <span
      ref={ref}
      aria-hidden
      className={cn(
        "spark-border",
        speed === "slow" && "spark-border--slow",
        !inView && "spark-border--paused",
        className,
      )}
    >
      <span className="spark-border__beam" />
    </span>
  );
}
