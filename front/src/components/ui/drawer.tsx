"use client"

import * as React from "react"
import { Drawer as DrawerPrimitive } from "vaul"
import { cn } from "@/lib/utils"

/** A swipe that asked to close a drawer its owner kept open ("Discard changes?"): vaul leaves it where the finger let go. */
function settleKeptDrawer(event: React.PointerEvent<HTMLDivElement>, open: boolean) {
  if (open) return
  const drawer = (event.target as HTMLElement).closest<HTMLElement>("[data-vaul-drawer]")
  requestAnimationFrame(() => {
    if (drawer?.dataset.state === "open") drawer.style.transform = "translate3d(0, 0, 0)"
  })
}

/**
 * vaul sets the drawer's height in pixels while a field in it has the focus, and keeps the first one it measured:
 * a phone turned on its side and back left the drawer at the sideways height. Once the phone has turned and no
 * keyboard covers it, the drawer is as tall as its content again.
 */
function useHeightAfterTurn(ref: React.RefObject<HTMLDivElement | null>) {
  React.useEffect(() => {
    const viewport = window.visualViewport
    if (!viewport) return
    const width = window.innerWidth
    let turned = false
    let frame = 0
    const onResize = () => {
      turned ||= window.innerWidth !== width
      if (!turned) return
      cancelAnimationFrame(frame)
      // After vaul's own handler of the same event.
      frame = requestAnimationFrame(() => {
        if (window.innerHeight - viewport.height < KEYBOARD_PX) ref.current?.style.removeProperty("height")
      })
    }
    viewport.addEventListener("resize", onResize)
    return () => {
      cancelAnimationFrame(frame)
      viewport.removeEventListener("resize", onResize)
    }
  }, [ref])
}

/** Less than this off the page's height is a browser bar, not a keyboard (vaul's own threshold). */
const KEYBOARD_PX = 60

function Drawer({
  shouldScaleBackground = true,
  ...props
}: React.ComponentProps<typeof DrawerPrimitive.Root>) {
  return (
    <DrawerPrimitive.Root
      shouldScaleBackground={shouldScaleBackground}
      onRelease={settleKeptDrawer}
      {...props}
    />
  )
}

function DrawerTrigger({
  ...props
}: React.ComponentProps<typeof DrawerPrimitive.Trigger>) {
  return <DrawerPrimitive.Trigger {...props} />
}

function DrawerPortal({
  ...props
}: React.ComponentProps<typeof DrawerPrimitive.Portal>) {
  return <DrawerPrimitive.Portal {...props} />
}

function DrawerClose({
  ...props
}: React.ComponentProps<typeof DrawerPrimitive.Close>) {
  return <DrawerPrimitive.Close {...props} />
}

function DrawerOverlay({
  className,
  ...props
}: React.ComponentProps<typeof DrawerPrimitive.Overlay>) {
  return (
    <DrawerPrimitive.Overlay
      className={cn("fixed inset-0 z-50 bg-black/50", className)}
      {...props}
    />
  )
}

function DrawerContent({
  className,
  children,
  ...props
}: React.ComponentProps<typeof DrawerPrimitive.Content>) {
  const ref = React.useRef<HTMLDivElement>(null)
  useHeightAfterTurn(ref)
  return (
    <DrawerPortal>
      <DrawerOverlay />
      <DrawerPrimitive.Content
        ref={ref}
        className={cn(
          "fixed inset-x-0 bottom-0 z-50 mt-24 flex h-auto flex-col rounded-t-3xl border-t border-line2 bg-card shadow-pop",
          className
        )}
        {...props}
      >
        <div className="mx-auto mt-3 mb-2 h-1 w-10 shrink-0 bg-line2" />
        {children}
      </DrawerPrimitive.Content>
    </DrawerPortal>
  )
}

function DrawerHeader({
  className,
  ...props
}: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn("grid gap-1.5 px-6 text-center sm:text-left", className)}
      {...props}
    />
  )
}

function DrawerFooter({
  className,
  ...props
}: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn("mt-auto flex flex-col gap-2 p-4", className)}
      {...props}
    />
  )
}

function DrawerTitle({
  className,
  ...props
}: React.ComponentProps<typeof DrawerPrimitive.Title>) {
  return (
    <DrawerPrimitive.Title
      className={cn("font-display text-xl font-title leading-tight tracking-[-0.015em]", className)}
      {...props}
    />
  )
}

function DrawerDescription({
  className,
  ...props
}: React.ComponentProps<typeof DrawerPrimitive.Description>) {
  return (
    <DrawerPrimitive.Description
      className={cn("text-sm text-muted-foreground", className)}
      {...props}
    />
  )
}

export {
  Drawer,
  DrawerPortal,
  DrawerOverlay,
  DrawerTrigger,
  DrawerClose,
  DrawerContent,
  DrawerHeader,
  DrawerFooter,
  DrawerTitle,
  DrawerDescription,
}
