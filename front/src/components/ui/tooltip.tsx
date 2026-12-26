"use client"

import * as React from "react"
import * as TooltipPrimitive from "@radix-ui/react-tooltip"

import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"

/**
 * Elements whose own tap already does something. A tooltip on one of these must
 * NOT also open on tap — the action is the response, a bubble on top of it is
 * noise. A *disabled* control is deliberately excluded: wrapping one in a span so
 * the tooltip can explain why it's dead is an established pattern here, and there
 * the tap has nothing else to do. So is an informational button (see
 * `isInformationalChild`), a "?" or "i" whose only job is the bubble — unless
 * the DOM makes it act anyway: a `<button>` without `type` inside a form submits.
 */
const ACTION_TRIGGER_SELECTOR = [
  "button",
  "a[href]",
  "input",
  "select",
  "textarea",
  "summary",
  '[role="button"]',
  '[role="link"]',
  '[role="switch"]',
  '[role="menuitem"]',
  '[role="menuitemcheckbox"]',
  '[role="menuitemradio"]',
  '[role="checkbox"]',
  '[role="radio"]',
  '[role="tab"]',
].join(",")

function isDisabled(el: Element) {
  return (
    el.hasAttribute("disabled") ||
    el.getAttribute("aria-disabled") === "true" ||
    el.hasAttribute("data-disabled")
  )
}

/**
 * Whether a tap on `trigger` acts on its own. The trigger itself may be the
 * control, a span around it (`<TooltipTrigger asChild><span><Button/>`) — then
 * the control the tap landed in, or the span's one control, decides — or an
 * icon span inside a native button or link, whose tap is that control's.
 */
function isActionTrigger(trigger: Element, target: EventTarget | null, informational: boolean) {
  if (trigger.matches(ACTION_TRIGGER_SELECTOR)) {
    if (isDisabled(trigger)) return false
    if (informational) {
      return (
        trigger instanceof HTMLButtonElement &&
        trigger.type !== "button" &&
        trigger.form !== null
      )
    }
    return true
  }
  const hit = target instanceof Element ? target.closest(ACTION_TRIGGER_SELECTOR) : null
  const control =
    hit && trigger.contains(hit)
      ? hit
      : trigger.children.length === 1 && trigger.children[0].matches(ACTION_TRIGGER_SELECTOR)
        ? trigger.children[0]
        : trigger.parentElement?.closest("button, a[href], summary") ?? null
  return control !== null && !isDisabled(control)
}

/**
 * How the user last moved focus. A focus that follows a pointer — a menu or
 * popover handing focus back to its trigger as it closes, a tap — opens no
 * hint: the bubble would stick over whatever comes next. A keyboard focus does.
 */
let pointerLast = false
if (typeof document !== "undefined") {
  document.addEventListener("keydown", () => { pointerLast = false }, true)
  document.addEventListener("pointerdown", () => { pointerLast = true }, true)
}

/** Props through which a tap on the trigger does something of its own. */
const ACTION_HANDLERS = [
  "onClick",
  "onPointerDown",
  "onPointerUp",
  "onMouseDown",
  "onMouseUp",
  "onTouchStart",
  "onTouchEnd",
] as const

function hasActionHandler(props: Record<string, unknown>) {
  return ACTION_HANDLERS.some((name) => props[name] != null)
}

/**
 * An `asChild` trigger's child that is a bare `<button>` or the shared `Button`
 * (not `asChild`) with no handler of its own, on it or on the trigger: the bubble
 * is all its tap does. Any other child — PopoverTrigger, DropdownMenuTrigger,
 * Link, a feature component — is not looked into: it may well act on the tap,
 * so it keeps the DOM check.
 */
function isInformationalChild(
  children: React.ReactNode,
  triggerProps: Record<string, unknown>
) {
  if (!React.isValidElement<Record<string, unknown>>(children)) return false
  const { type, props } = children
  const button = type === "button" || (type === Button && !props.asChild)
  return button && !hasActionHandler(props) && !hasActionHandler(triggerProps)
}

type TapContextValue = {
  onTriggerPointerDown: (
    event: React.PointerEvent<HTMLElement>,
    informational: boolean
  ) => void
  onTriggerClick: () => void
  onContentPointerDown: (event: React.PointerEvent<HTMLElement>) => void
  /** Hover/focus reached this trigger first: true when its bubble may open. */
  willOpen: () => boolean
  close: () => void
}

const TapContext = React.createContext<TapContextValue | null>(null)

function TooltipProvider({
  delayDuration = 300,
  ...props
}: React.ComponentProps<typeof TooltipPrimitive.Provider>) {
  return (
    <TooltipPrimitive.Provider
      data-slot="tooltip-provider"
      delayDuration={delayDuration}
      {...props}
    />
  )
}

/**
 * Radix tooltips are hover/focus only — the trigger closes them on both
 * `pointerdown` and `click`, so on a phone a tooltip can never be read.
 *
 * We don't fight those handlers (preventing them would break the trigger's own
 * click, links and submits): we let them run and flip the state back in the next
 * animation frame, which is why `Tooltip` keeps the open state itself. A second
 * tap closes it again; tapping outside, Escape and scrolling already close it
 * through Radix's own dismiss layer.
 *
 * Taps are taken over only where they're free — see `isActionTrigger`: a plain
 * trigger, a disabled control, or an info-only `<button>`/`Button` with no
 * handler that doesn't submit a form. Pass `tapToOpen={false}` to opt a site out
 * (an informational trigger sitting inside a clickable card), or `tapToOpen` to
 * force it on (a button whose handler only feeds the bubble).
 */
function Tooltip({
  open: openProp,
  defaultOpen,
  onOpenChange,
  tapToOpen,
  canOpen,
  children,
  ...props
}: React.ComponentProps<typeof TooltipPrimitive.Root> & {
  /**
   * Undefined = auto: on for every trigger that isn't an enabled control, and
   * for an info-only button (no handler, not a form submit).
   */
  tapToOpen?: boolean
  /** Asked on every open (hover, focus, tap); false keeps the bubble shut. */
  canOpen?: () => boolean
}) {
  const [internalOpen, setInternalOpen] = React.useState(defaultOpen ?? false)
  const open = openProp ?? internalOpen
  const controlled = openProp !== undefined

  // Same semantics as Radix's useControllableState: while the consumer drives
  // `open`, our own state stays where it was.
  const setOpen = (next: boolean) => {
    if (next && canOpen && !canOpen()) return
    if (!controlled) setInternalOpen(next)
    onOpenChange?.(next)
  }

  const tap = React.useRef({ touch: false, wasOpen: false, action: false })
  const frame = React.useRef(0)
  React.useEffect(() => {
    const pending = frame
    return () => cancelAnimationFrame(pending.current)
  }, [])

  // Rebuilt every render on purpose: the handlers have to see this render's
  // `open`/`tapToOpen`, and a ref read during render is not allowed.
  const value: TapContextValue = {
    onTriggerPointerDown: (event, informational) => {
      tap.current = {
        touch: event.pointerType === "touch" || event.pointerType === "pen",
        // Read before Radix's own pointerdown handler closes it.
        wasOpen: open,
        action:
          event.currentTarget instanceof Element &&
          isActionTrigger(event.currentTarget, event.target, informational),
      }
    },
    onTriggerClick: () => {
      const { touch, wasOpen, action } = tap.current
      // A click without a preceding touch pointerdown (keyboard, mouse) is none
      // of our business.
      tap.current.touch = false
      if (!touch || controlled) return
      if (!(tapToOpen ?? !action)) return
      cancelAnimationFrame(frame.current)
      frame.current = requestAnimationFrame(() => setOpen(!wasOpen))
    },
    onContentPointerDown: (event) => {
      if (event.pointerType === "touch" || event.pointerType === "pen") {
        setOpen(false)
      }
    },
    willOpen: () => !canOpen || canOpen(),
    close: () => {
      if (open) setOpen(false)
    },
  }

  return (
    <TooltipProvider>
      <TapContext.Provider value={value}>
        <TooltipPrimitive.Root
          data-slot="tooltip"
          open={open}
          onOpenChange={setOpen}
          {...props}
        >
          {children}
        </TooltipPrimitive.Root>
      </TapContext.Provider>
    </TooltipProvider>
  )
}

/**
 * Hover and focus events a trigger nested inside another one already took:
 * the innermost hint shows, the outer one closes (a native title did the same).
 */
const claimedEvents = new WeakSet<Event>()

function claimOrYield(
  event: React.SyntheticEvent<HTMLElement>,
  tap: TapContextValue | null
) {
  if (claimedEvents.has(event.nativeEvent)) {
    // Radix skips its own open on a prevented event (composeEventHandlers).
    event.preventDefault()
    tap?.close()
  } else if (tap?.willOpen() !== false) {
    claimedEvents.add(event.nativeEvent)
  }
}

function TooltipTrigger({
  onPointerDown,
  onPointerMove,
  onFocus,
  onClick,
  ...props
}: React.ComponentProps<typeof TooltipPrimitive.Trigger>) {
  const tap = React.useContext(TapContext)
  const informational =
    props.asChild === true &&
    isInformationalChild(props.children, { onPointerDown, onClick, ...props })
  return (
    <TooltipPrimitive.Trigger
      data-slot="tooltip-trigger"
      onPointerDown={(event) => {
        onPointerDown?.(event)
        tap?.onTriggerPointerDown(event, informational)
      }}
      onPointerMove={(event) => {
        onPointerMove?.(event)
        if (event.pointerType !== "touch") claimOrYield(event, tap)
      }}
      onFocus={(event) => {
        onFocus?.(event)
        if (pointerLast) {
          // Radix skips its own open on a prevented event; an outer hint yields too.
          event.preventDefault()
          claimedEvents.add(event.nativeEvent)
          tap?.close()
        } else claimOrYield(event, tap)
      }}
      onClick={(event) => {
        onClick?.(event)
        tap?.onTriggerClick()
      }}
      {...props}
    />
  )
}

function TooltipContent({
  className,
  sideOffset = 4,
  collisionPadding = 8,
  onPointerDown,
  ...props
}: React.ComponentProps<typeof TooltipPrimitive.Content>) {
  const tap = React.useContext(TapContext)
  return (
    <TooltipPrimitive.Portal>
      <TooltipPrimitive.Content
        data-slot="tooltip-content"
        sideOffset={sideOffset}
        collisionPadding={collisionPadding}
        onPointerDown={(event) => {
          onPointerDown?.(event)
          tap?.onContentPointerDown(event)
        }}
        className={cn(
          "z-[100] max-w-[240px] rounded-lg bg-foreground px-3 py-2 text-xs text-background shadow-float",
          "animate-in fade-in-0 zoom-in-95",
          "data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:zoom-out-95",
          "data-[side=bottom]:slide-in-from-top-2",
          "data-[side=left]:slide-in-from-right-2",
          "data-[side=right]:slide-in-from-left-2",
          "data-[side=top]:slide-in-from-bottom-2",
          className
        )}
        {...props}
      />
    </TooltipPrimitive.Portal>
  )
}

function clipsItself(el: Element) {
  return el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1
}

/** True when the element's text, or a `truncate`/`line-clamp-*` child's, is cut off. */
function isClipped(el: HTMLElement | null) {
  if (el === null) return false
  return clipsItself(el) || Array.from(el.querySelectorAll("*")).some(clipsItself)
}

/**
 * A plain hover hint in one line — the app's replacement for a native `title`
 * attribute (lint bans those):
 * `<Hint content={hint}><span>…</span></Hint>`.
 *
 * - The child is the trigger (`asChild`): a DOM element or a component that
 *   forwards its ref and props. Empty `content` keeps the bubble shut; the
 *   tree stays the same, so a hint that comes and goes never remounts the
 *   control under it (its focus, its state).
 * - `clipped`: for a `truncate`/`line-clamp` label whose hint is its own full
 *   text — the bubble opens only while the text is actually cut off, so it
 *   never just repeats what is on screen.
 * - A child with a `disabled` prop sits in a span (always, so a toggle never
 *   remounts it); disabled, it gets no pointer events and the focusable span
 *   carries the hint — the reason it is dead
 *   still shows, on a tap too. The span is a one-cell grid, so the control
 *   keeps its size; `wrapperClassName` places it where the control itself
 *   was placed (`flex-1`, `ml-auto`).
 * - Tap behaviour is `Tooltip`'s: silent on an enabled control (its tap acts),
 *   on elsewhere; `tapToOpen={false}` for a hint inside a clickable card.
 */
function Hint({
  content,
  children,
  clipped = false,
  tapToOpen,
  side,
  align,
  className,
  wrapperClassName,
}: {
  content: React.ReactNode
  children: React.ReactElement
  clipped?: boolean
  tapToOpen?: boolean
  side?: React.ComponentProps<typeof TooltipPrimitive.Content>["side"]
  align?: React.ComponentProps<typeof TooltipPrimitive.Content>["align"]
  className?: string
  wrapperClassName?: string
}) {
  // Typed as Radix's trigger ref; it is whatever element ends up the trigger.
  const trigger = React.useRef<HTMLButtonElement>(null)
  const empty = content == null || content === false || content === ""
  const childProps = React.isValidElement<{ disabled?: unknown; className?: string }>(children)
    ? children.props
    : null
  // A control that can be disabled is wrapped while enabled too, so turning it
  // off and on never remounts it (its focus, its state, a held reference).
  const wrapped = typeof childProps?.disabled === "boolean"
  const disabled = childProps?.disabled === true
  const dead = disabled && !empty
  return (
    <Tooltip
      // Enabled, the control's own tap acts; the span would read as a plain trigger.
      tapToOpen={tapToOpen ?? (wrapped && !disabled ? false : undefined)}
      canOpen={empty ? () => false : clipped ? () => isClipped(trigger.current) : undefined}
    >
      {/* Marked a trigger only while it has something to say: a card asks
          `[data-slot=tooltip-trigger]` whether a child answers hover itself. */}
      <TooltipTrigger asChild ref={trigger} data-slot={empty ? undefined : "tooltip-trigger"}>
        {wrapped ? (
          // A grid of one cell sizes like the control would alone: it hugs it
          // inline and fills a stretched cell. Disabled, the control takes no
          // pointer events, so the span carries the hint, on a tap too, and a
          // tap stays here as one on a disabled control never reaches the card
          // around it. With no hint the span is no box.
          <span
            tabIndex={dead ? 0 : undefined}
            className={empty ? "contents" : cn("inline-grid", wrapperClassName)}
            onClick={dead ? (event) => event.stopPropagation() : undefined}
          >
            {React.cloneElement(
              children as React.ReactElement<{ className?: string }>,
              { className: cn(childProps?.className, dead && "pointer-events-none") }
            )}
          </span>
        ) : (
          children
        )}
      </TooltipTrigger>
      <TooltipContent
        side={side}
        align={align}
        className={cn("whitespace-pre-line [overflow-wrap:anywhere]", className)}
      >
        {empty ? null : content}
      </TooltipContent>
    </Tooltip>
  )
}

export { Tooltip, TooltipTrigger, TooltipContent, TooltipProvider, Hint }
