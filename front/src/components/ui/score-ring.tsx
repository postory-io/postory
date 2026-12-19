"use client";

import { useEffect } from "react";
import {
  animate,
  motion,
  useMotionValue,
  useReducedMotion,
  useTransform,
} from "framer-motion";

import { cn } from "@/lib/utils";

interface ScoreRingProps {
  /** 0–100, or null for a run that produced no score. */
  score: number | null;
  /** Semantic stroke color resolved by the owning feature. */
  stroke: string;
  /** Accessible description supplied by the owning surface. */
  label: string;
  /** Outer pixel size. */
  size?: number;
  className?: string;
}

const R = 62;
const CIRCUMFERENCE = 2 * Math.PI * R;

/**
 * Compact circular gauge. The caller supplies semantic color and accessible copy;
 * track color follows the card through currentColor.
 *
 * The arc sweeps and the number counts up on mount. Both are skipped outright
 * for reduced motion — a number that ticks is still motion.
 */
export function ScoreRing({ score, stroke, label, size = 88, className }: ScoreRingProps) {
  const reduceMotion = useReducedMotion();
  const pct = score == null ? 0 : Math.max(0, Math.min(100, score));

  // Start at 0 on both sides: useReducedMotion() is null on the server, so
  // seeding from it hydrates a different arc and number (mismatch); the effect
  // jumps straight to the score when motion is reduced.
  const progress = useMotionValue(0);
  const offset = useTransform(progress, (v) => CIRCUMFERENCE * (1 - v / 100));
  const shown = useTransform(progress, (v) => Math.round(v));

  useEffect(() => {
    if (reduceMotion) {
      progress.set(pct);
      return;
    }
    const controls = animate(progress, pct, {
      duration: 0.9,
      ease: [0.22, 1, 0.36, 1],
    });
    return () => controls.stop();
  }, [pct, progress, reduceMotion]);

  return (
    <div
      className={cn("relative shrink-0", className)}
      style={{ width: size, height: size }}
      role="img"
      aria-label={label}
    >
      <svg viewBox="0 0 140 140" className="h-full w-full -rotate-90">
        <circle
          cx="70"
          cy="70"
          r={R}
          fill="none"
          stroke="currentColor"
          className="text-line2"
          strokeWidth="6"
        />
        <motion.circle
          cx="70"
          cy="70"
          r={R}
          fill="none"
          stroke={stroke}
          strokeWidth="7"
          strokeLinecap="butt"
          strokeDasharray={CIRCUMFERENCE}
          // Also as a style: a `var(--token)` stroke resolves in CSS in every
          // engine, where a presentation attribute is not guaranteed to.
          style={{ stroke, strokeDashoffset: offset }}
        />
      </svg>
      <div className="absolute inset-0 flex items-center justify-center">
        <span className="font-display text-2xl font-extrabold leading-none tracking-[-0.02em] tabular-nums text-foreground">
          {/* A MotionValue renders as its own text node, so counting up costs
              no React re-render per frame. */}
          {score == null ? "—" : <motion.span>{shown}</motion.span>}
        </span>
      </div>
    </div>
  );
}
