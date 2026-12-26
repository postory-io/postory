"use client"

import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react"
import { Info, PenLine, RotateCcw } from "lucide-react"
import { useIntl } from "react-intl"
import { Button } from "@/components/ui/button"
import { PlatformAvatar } from "@/components/ui/platform-avatar"
import { cn } from "@/lib/utils"
import type { ComposerView } from "@/components/post/composerContext"
import { Hint } from "@/components/ui/tooltip"
import { accountLabel } from "@/lib/platformNames"
import { lineKey, scrolledBy } from "@/lib/direction"

/**
 * "All channels" and one tab per ticked channel. A channel's tab shows the
 * shared text until the user asks for its own ("Edit only for @handle"); then
 * it says "Custom text" and offers the shared text back. When the shared text
 * changes after a channel got its own, a quiet line offers to update it — on
 * that channel's tab, and on "All channels" naming every channel it misses.
 * Shown from one ticked channel (its tab is where "Edit only for" lives).
 */
export function ComposerVersionTabs({ c }: { c: ComposerView }) {
  const intl = useIntl()
  const {
    variantConnectors, activeCopyTarget, setActiveCopyTarget, setSharedCopyPinned, versionedCopyIds,
    invalidPublishTargetIds, scheduleTargetErrors, customizeFor, revertToShared, staleVersionIds,
    refreshVersionFromShared, keepVersion, assistantBusy, aiVersionIds,
  } = c
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([])
  // Many channels run past the strip's edge: the edge that hides some fades, and the open tab is brought into view.
  const stripRef = useRef<HTMLDivElement>(null)
  const [edges, setEdges] = useState({ start: false, end: false })
  const measure = useCallback(() => {
    const el = stripRef.current
    if (!el) return
    const start = scrolledBy(el) > 1
    const end = scrolledBy(el) + el.clientWidth < el.scrollWidth - 1
    setEdges((prev) => (prev.start === start && prev.end === end ? prev : { start, end }))
  }, [])
  const shown = variantConnectors.length > 0
  useEffect(() => {
    const el = stripRef.current
    if (!shown || !el) return
    el.addEventListener("scroll", measure, { passive: true })
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure)
    observer?.observe(el)
    return () => {
      el.removeEventListener("scroll", measure)
      observer?.disconnect()
    }
  }, [shown, measure])
  useEffect(() => {
    const el = stripRef.current
    const tab = el?.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]')
    if (!el || !tab) return
    // Sideways only: `scrollIntoView` would also scroll the pane, which an issue's click scrolls to its field.
    const box = el.getBoundingClientRect()
    const rect = tab.getBoundingClientRect()
    const gutter = 32
    if (rect.left < box.left) el.scrollLeft += rect.left - box.left - gutter
    else if (rect.right > box.right) el.scrollLeft += rect.right - box.right + gutter
  }, [activeCopyTarget, shown])
  // The tabs' own width changes with the channels and their marks, not the strip's.
  const widthKey = variantConnectors.map((connector) => `${connector.id}:${versionedCopyIds.has(connector.id)}:${aiVersionIds.has(connector.id)}`).join("|")
  useEffect(measure, [measure, activeCopyTarget, widthKey])
  if (!shown) return null

  const options = ["shared", ...variantConnectors.map((connector) => connector.id)]
  const pick = (target: string) => {
    if (target === "shared") setSharedCopyPinned(true)
    else setSharedCopyPinned(false)
    setActiveCopyTarget(target)
  }
  const onKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const step = lineKey(event.key) === "ArrowRight" ? 1 : lineKey(event.key) === "ArrowLeft" ? -1 : 0
    if (!step) return
    event.preventDefault()
    const next = (index + step + options.length) % options.length
    pick(options[next])
    tabRefs.current[next]?.focus()
  }
  const active = variantConnectors.find((connector) => connector.id === activeCopyTarget) ?? null
  const handle = accountLabel(active)
  const custom = !!active && versionedCopyIds.has(active.id)
  const stale = !!active && staleVersionIds.has(active.id)
  const invalid = new Set([...invalidPublishTargetIds, ...Object.keys(scheduleTargetErrors)])
  // On "All channels": the channels whose own text this edit doesn't reach.
  const staleOthers = active ? [] : variantConnectors.filter((connector) => staleVersionIds.has(connector.id))

  return (
    <div className="flex flex-col gap-2" data-testid="composer-version-tabs">
      <div className="relative">
        <div
          ref={stripRef}
          role="tablist"
          aria-label={intl.formatMessage({ id: "composer.versions.label", defaultMessage: "Text per channel" })}
          // The base line is an inset shadow and the sideways scrollbar is hidden:
          // nothing hangs out of a box that scrolls (a stray vertical scrollbar).
          className="flex gap-1 overflow-x-auto shadow-[inset_0_-1px_0_var(--line2)] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
        >
          {options.map((target, index) => {
            const connector = variantConnectors.find((item) => item.id === target)
            const selected = activeCopyTarget === target
            const own = !!connector && versionedCopyIds.has(connector.id)
            return (
              <button
                key={target}
                ref={(node) => { tabRefs.current[index] = node }}
                type="button"
                role="tab"
                aria-selected={selected}
                tabIndex={selected ? 0 : -1}
                data-testid={connector ? "composer-version-tab" : "composer-version-tab-all"}
                data-version-target={target}
                onClick={() => pick(target)}
                onKeyDown={(event) => onKeyDown(event, index)}
                className={cn(
                  "inline-flex h-9 shrink-0 items-center gap-1.5 px-2.5 text-xs font-medium pointer-coarse:h-11 transition-colors cursor-pointer",
                  selected
                    ? "text-ink shadow-[inset_0_-2px_0_var(--accent)]"
                    : "text-dim hover:text-ink",
                )}
              >
                {connector ? (
                  <>
                    <PlatformAvatar
                      platform={connector.platform}
                      avatarUrl={connector.platform_avatar_url}
                      username={connector.platform_username}
                      displayName={connector.platform_display_name}
                      size={18}
                    />
                    <span className="ltr-run max-w-32 truncate">{accountLabel(connector)}</span>
                    {own && aiVersionIds.has(connector.id) && (
                      <Hint content={intl.formatMessage({ id: "composer.versions.ai_written", defaultMessage: "Written by AI for this channel" })} tapToOpen={false}>
                        <span
                          data-testid="composer-version-ai"
                          className="rounded-sm bg-spot/15 px-1 text-[10px] font-semibold leading-4 text-spot-text"
                        >
                          {intl.formatMessage({ id: "composer.versions.ai_badge", defaultMessage: "AI" })}
                        </span>
                      </Hint>
                    )}
                    {(own || invalid.has(connector.id)) && (
                      <span
                        aria-label={invalid.has(connector.id)
                          ? intl.formatMessage({ id: "composer.versions.has_issue", defaultMessage: "has an issue" })
                          : staleVersionIds.has(connector.id)
                            ? intl.formatMessage({ id: "composer.versions.custom_stale", defaultMessage: "Custom text — shared text changed" })
                            : intl.formatMessage({ id: "composer.versions.custom", defaultMessage: "Custom text" })}
                        className={cn("size-1.5 rounded-full", invalid.has(connector.id) ? "bg-block" : "bg-accent")}
                      />
                    )}
                  </>
                ) : (
                  intl.formatMessage({ id: "composer.versions.all_channels", defaultMessage: "All channels" })
                )}
              </button>
            )
          })}
        </div>
        {/* bottom-px: the base line stays whole under them. */}
        <span
          aria-hidden
          data-testid="composer-version-fade-start"
          className={cn(
            "pointer-events-none absolute top-0 bottom-px left-0 w-8 bg-gradient-to-r from-background to-transparent transition-opacity rtl:bg-gradient-to-l",
            edges.start ? "opacity-100" : "opacity-0",
          )}
        />
        <span
          aria-hidden
          data-testid="composer-version-fade-end"
          className={cn(
            "pointer-events-none absolute top-0 bottom-px right-0 w-8 bg-gradient-to-l from-background to-transparent transition-opacity rtl:bg-gradient-to-r",
            edges.end ? "opacity-100" : "opacity-0",
          )}
        />
      </div>

      {active && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs text-muted-foreground" data-testid="composer-version-note">
          {custom ? (
            <>
              <span className="inline-flex items-center gap-1 font-medium text-ink">
                <PenLine className="size-3.5" aria-hidden="true" />
                {intl.formatMessage({ id: "composer.versions.custom_for", defaultMessage: "Custom text for {handle}" }, { handle })}
              </span>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                disabled={assistantBusy}
                onClick={() => revertToShared(active.id)}
                data-testid="composer-version-use-shared"
                className="h-7 gap-1 px-2 text-xs"
              >
                <RotateCcw className="size-3.5" />
                {intl.formatMessage({ id: "composer.versions.use_shared", defaultMessage: "Use shared text again" })}
              </Button>
            </>
          ) : (
            <>
              <span>
                {intl.formatMessage({ id: "composer.versions.uses_shared", defaultMessage: "{handle} gets the text from All channels." }, { handle })}
              </span>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={assistantBusy}
                onClick={() => customizeFor(active.id)}
                data-testid="composer-version-customize"
                className="h-7 gap-1 px-2 text-xs"
              >
                <PenLine className="size-3.5" />
                {intl.formatMessage({ id: "composer.versions.edit_only_for", defaultMessage: "Edit only for {handle}" }, { handle })}
              </Button>
            </>
          )}
        </div>
      )}

      {staleOthers.length > 0 && (
        <div
          role="status"
          data-testid="composer-version-stale-all"
          className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg bg-muted/60 px-2.5 py-1.5 text-xs text-muted-foreground"
        >
          <span className="inline-flex items-start gap-1">
            <Info className="mt-px size-3.5 shrink-0" aria-hidden="true" />
            <span>
              {intl.formatMessage(
                {
                  id: "composer.versions.stale_others",
                  defaultMessage: "{handles} {count, plural, one {keeps its own text} other {keep their own text}}, so this change isn't there.",
                },
                {
                  count: staleOthers.length,
                  handles: (
                    <span key="handles">
                      {staleOthers.map((connector, index) => (
                        <span key={connector.id}>
                          {index > 0 && ", "}
                          <button
                            type="button"
                            onClick={() => pick(connector.id)}
                            data-testid="composer-version-stale-handle"
                            className="tap-target font-medium text-ink hover:underline underline-offset-2 cursor-pointer"
                          >
                            {accountLabel(connector)}
                          </button>
                        </span>
                      ))}
                    </span>
                  ),
                },
              )}
            </span>
          </span>
          <button
            type="button"
            onClick={() => staleOthers.forEach((connector) => refreshVersionFromShared(connector.id))}
            data-testid="composer-version-stale-all-update"
            className="tap-target font-medium text-spot-text hover:underline underline-offset-2 cursor-pointer"
          >
            {intl.formatMessage({ id: "composer.versions.update", defaultMessage: "Update to the shared text" })}
          </button>
          <button
            type="button"
            onClick={() => staleOthers.forEach((connector) => keepVersion(connector.id))}
            data-testid="composer-version-stale-all-keep"
            className="tap-target hover:text-foreground hover:underline underline-offset-2 cursor-pointer"
          >
            {intl.formatMessage({ id: "composer.versions.keep", defaultMessage: "Keep mine" })}
          </button>
        </div>
      )}

      {active && stale && (
        <div
          role="status"
          data-testid="composer-version-stale"
          className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg bg-muted/60 px-2.5 py-1.5 text-xs text-muted-foreground"
        >
          <span className="inline-flex items-center gap-1">
            <Info className="size-3.5 shrink-0" aria-hidden="true" />
            {intl.formatMessage({ id: "composer.versions.stale", defaultMessage: "The shared text changed since you customised this one." })}
          </span>
          <button
            type="button"
            onClick={() => refreshVersionFromShared(active.id)}
            className="tap-target font-medium text-spot-text hover:underline underline-offset-2 cursor-pointer"
          >
            {intl.formatMessage({ id: "composer.versions.update", defaultMessage: "Update to the shared text" })}
          </button>
          <button
            type="button"
            onClick={() => keepVersion(active.id)}
            className="tap-target hover:text-foreground hover:underline underline-offset-2 cursor-pointer"
          >
            {intl.formatMessage({ id: "composer.versions.keep", defaultMessage: "Keep mine" })}
          </button>
        </div>
      )}
    </div>
  )
}
