"use client"

import dynamic from "next/dynamic"
import { Children, type ComponentProps, type ReactNode } from "react"
import { useIntl } from "react-intl"
import type { ModelMenuSection, SubscriptionModelLabel } from "@/hooks/useModelMenu"
import { cn } from "@/lib/utils"
import { useResponsiveDropdown } from "@/components/ui/responsive-dropdown"

export { startCommandShownBefore } from "@/hooks/useModelMenu"

// `loading` gives each its own Suspense boundary: without one, next/dynamic suspends to the page's, and the
// first open of a model menu hid the whole page until this chunk came.
const LazyMenuSections = dynamic(() => import("./subscriptionModelSections").then((m) => m.MenuModelSections), { loading: () => null })
const LazyStatusNote = dynamic(() => import("./subscriptionModelSections").then((m) => m.SectionStatusNote), { loading: () => null })

/** The API models' heading while subscription models are offered beside them: "Model" alone would not tell them apart. */
export function useApiModelHeading(): string {
  const { formatMessage } = useIntl()
  return formatMessage({ id: "model_sections.api_model", defaultMessage: "API model" })
}

/** Optional subscription presentation is never loaded for an API-only catalogue. */
export function MenuModelColumns({ sections, children, ...rest }: ComponentProps<typeof LazyMenuSections> & { children: ReactNode }) {
  const { isMobile } = useResponsiveDropdown()
  const apiHeading = useApiModelHeading()
  if (sections.length === 0) return <>{children}</>
  const list = <MenuModelSections sections={sections} {...rest} />
  if (Children.count(children) === 0) return <>{list}</>
  const api = (
    <div role="group" aria-label={apiHeading}>
      <div className="px-3 pb-0.5 pt-1.5 text-xs text-muted-foreground">{apiHeading}</div>
      {children}
    </div>
  )
  if (isMobile) return <>{api}{list}</>
  return (
    <div className="flex" data-testid="model-menu-columns">
      <div className="flex min-w-0 flex-col">{api}</div>
      {/* Its first section's top rule gives way to the column's own left rule. */}
      <div className="ml-1 flex shrink-0 flex-col border-l border-border pl-1 [&>:first-child]:mt-0 [&>:first-child]:border-t-0 [&>:first-child]:pt-0">
        {list}
      </div>
    </div>
  )
}

export function MenuModelSections(props: ComponentProps<typeof LazyMenuSections>) {
  return props.sections.length ? <LazyMenuSections {...props} /> : null
}
export function PanelModelColumns({ models, sections, split }: {
  models: ReactNode
  sections: ReactNode
  /** The columns' widths where the API rows are the wider ones (the image models: a line each and a price). */
  split?: string
}) {
  return (
    // A hint that wraps leaves no word alone on its last line.
    <div className="@container gap-y-[inherit] [&_span]:text-pretty">
      {/* The sections' rows carry more (a writer's "who writes and assists" line): six elevenths. */}
      <div className={cn("grid gap-x-3 gap-y-[inherit]", split ?? "@[40rem]:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]")}>
        <div className="flex min-w-0 flex-col gap-y-[inherit]">{models}</div>
        <div
          data-testid="model-sections-column"
          className="flex min-w-0 flex-col gap-y-[inherit] @[40rem]:border-l @[40rem]:border-line2 @[40rem]:pl-3 @[40rem]:[&>:first-child]:mt-0 @[40rem]:[&>:first-child]:border-t-0 @[40rem]:[&>:first-child]:pt-0"
        >
          {sections}
        </div>
      </div>
    </div>
  )
}

export function SectionStatusNote(props: ComponentProps<typeof LazyStatusNote>) {
  return <LazyStatusNote {...props} />
}
export const PANEL_WIDE_WIDTH = "w-[min(calc(100vw-16px),760px)]"

/** A short state word for a trigger's name and hint ("not logged in"); null while ready. */
export function useSectionStateWord(state: ModelMenuSection["state"] | undefined): string | null {
  const { formatMessage } = useIntl()
  if (state === "logged_out") return formatMessage({ id: "model_sections.state_logged_out", defaultMessage: "not logged in" })
  if (state === "limited") return formatMessage({ id: "model_sections.state_limited", defaultMessage: "usage limit reached" })
  if (state === "unavailable") return formatMessage({ id: "model_sections.state_unavailable", defaultMessage: "local AI not running" })
  return null
}

/** A selected subscription model's trigger words: the face is the short "Claude Sonnet 5.6" (the
 * toolbar ran too long), `name` — the tooltip and accessible name — says "(subscription)" and its state while not ready. */
export function useSubscriptionTriggerName(label: SubscriptionModelLabel | null): { text: string; name: string; ready: boolean } | null {
  const { formatMessage } = useIntl()
  const stateWord = useSectionStateWord(label?.state)
  if (!label) return null
  return {
    text: label.menuName,
    name: stateWord
      ? formatMessage({ id: "model_sections.model_state", defaultMessage: "{name} (subscription, {state})" }, { name: label.menuName, state: stateWord })
      : label.name,
    ready: label.ready,
  }
}

/** The amber dot over a trigger's mark while its subscription is not ready (the trigger's name says why). */
export function NotReadyDot({ className }: { className?: string }) {
  return (
    <span
      aria-hidden
      data-testid="model-not-ready-dot"
      className={cn("absolute -right-0.5 -top-0.5 size-2 rounded-full bg-wait ring-2 ring-background", className)}
    />
  )
}
