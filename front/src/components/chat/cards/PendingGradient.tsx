"use client";

import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";

import { cn } from "@/lib/utils";

import "./pendingGradient.css";

/**
 * The look of a photo or video being made: one flowing gradient (pendingGradient.css), teal and lime, the same
 * for both (the photo's own warm colours were dropped). `children` sit over it, bottom left
 * (a status line). Paused while off screen, still under prefers-reduced-motion.
 */
export function PendingGradient({ className, style, testId, children }: {
  className?: string;
  style?: CSSProperties;
  testId?: string;
  children?: ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [paused, setPaused] = useState(false);

  useEffect(() => {
    const node = ref.current;
    if (!node || typeof IntersectionObserver === "undefined") return;
    // The newest entry: a card mounted below the fold and scrolled in by the chat at once gets both in one call.
    const seen = new IntersectionObserver((entries) => setPaused(!(entries.at(-1)?.isIntersecting ?? true)));
    seen.observe(node);
    return () => seen.disconnect();
  }, []);

  return (
    <div
      ref={ref}
      data-testid={testId}
      data-paused={paused ? "" : undefined}
      // A photo or video the user just started at the end of the chat: the chat scrolls to it and follows it.
      data-chat-follow=""
      className={cn("pg relative overflow-hidden", className)}
      style={style}
    >
      <span aria-hidden className="pg-blob pg-blob--1" />
      <span aria-hidden className="pg-blob pg-blob--2" />
      <span aria-hidden className="pg-blob pg-blob--3" />
      <span aria-hidden className="pg-blob pg-blob--4" />
      <span aria-hidden className="pg-shade" />
      {children}
    </div>
  );
}
