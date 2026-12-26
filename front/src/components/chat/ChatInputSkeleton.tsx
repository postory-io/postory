"use client"

import { FormattedMessage } from "react-intl"

import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"

import { GLASS_BOX } from "./composer/glass"

interface ChatInputSkeletonProps {
  simple: boolean
  /** The full input draws a footer bar under its toolbar (the Formatter's); none otherwise. */
  footer: boolean
  /** The full input's textarea rows: the field's height, 24px a row. */
  rows: number
  className?: string
  /** The reference data did not load: the same box says so, with Try again. */
  onRetry?: () => void
}

/**
 * The composer's shape while its reference data loads, row for row, so the
 * loaded one takes its place without a jump. The full input: the attach tile and the
 * field, then the toolbar (format row and Send, 36px controls), and a footer bar only when
 * the host brings one — the format row lives in the toolbar, not a bar below.
 */
export function ChatInputSkeleton({ simple, footer, rows, className, onRetry }: ChatInputSkeletonProps) {
  return (
    <div className={cn("w-full", !simple && "max-w-4xl", className)}>
      <div className={cn(GLASS_BOX, "relative overflow-hidden", onRetry && "[&>*:not([role=alert])]:invisible")}>
        {onRetry && (
          <div role="alert" data-testid="chat-composer-failed" className="absolute inset-0 flex flex-wrap content-center items-center justify-center gap-x-3 gap-y-2 px-4 text-center text-sm text-muted-foreground">
            <FormattedMessage id="chat.input.load_failed" defaultMessage="Couldn't load the message box." />
            <Button type="button" variant="outline" size="sm" onClick={onRetry}>
              <FormattedMessage id="chat.session.try_again" defaultMessage="Try again" />
            </Button>
          </div>
        )}
        <div className="flex items-start gap-3 px-4 pt-4 pb-1 sm:gap-4">
          {/* The attach tile (none: a host with its own footer). */}
          {!footer && <div className={cn("size-12 shrink-0 animate-pulse rounded-xl bg-muted", !simple && "sm:size-16")} />}
          {simple ? (
            <div className="h-[3.25rem] flex-1 animate-pulse rounded bg-muted" />
          ) : (
            // Inline-block like the textarea, so it sits on the same baseline gap.
            // `data-composer-field`: a host that sizes the field (the start page's
            // start.css) sizes this one the same.
            <div data-composer-field className="inline-block min-w-0 flex-1 animate-pulse rounded bg-muted" style={{ height: `${rows * 1.5}rem` }} />
          )}
        </div>
        {simple ? (
          <>
            {/* Config button (left) + model & send (right) */}
            <div className="flex items-center justify-between px-3 pb-3">
              <div className="h-8 w-8 animate-pulse rounded-lg bg-muted" />
              <div className="flex items-center gap-2">
                <div className="h-8 w-8 animate-pulse rounded-md bg-muted" />
                <div className="h-8 w-8 animate-pulse bg-muted" />
              </div>
            </div>
            {/* Quick actions bar: icon-only buttons */}
            <div className="border-t border-glass-line px-3 py-2">
              <div className="flex flex-nowrap items-center justify-start gap-2">
                {[1, 2, 3, 4, 5, 6, 7].map((i) => (
                  <div key={i} className="h-8 w-10 animate-pulse rounded-md bg-muted" />
                ))}
              </div>
            </div>
          </>
        ) : (
          <>
            {/* The toolbar: format row (left), Send (right) */}
            <div className="flex items-center justify-between gap-2 px-3 pb-3">
              <div className="flex items-center gap-1">
                <div className="h-9 w-9 animate-pulse rounded-lg bg-muted" />
                <div className="h-9 w-24 animate-pulse rounded-lg bg-muted" />
              </div>
              <div className="h-9 w-9 animate-pulse rounded-lg bg-muted" />
            </div>
            {footer && (
              <div className="border-t border-glass-line px-3 py-2">
                <div className="h-8 w-24 animate-pulse rounded-md bg-muted" />
              </div>
            )}
          </>
        )}
      </div>
    </div>
  )
}
