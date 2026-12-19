"use client"

import * as React from "react"
import * as DialogPrimitive from "@radix-ui/react-dialog"
import { cva, type VariantProps } from "class-variance-authority"
import { XIcon } from "lucide-react"

import { cn } from "@/lib/utils"
import { shouldPreventOverlayDismiss } from "@/lib/radixPopper"
import { useUiMessage } from "@/components/ui/use-ui-message"
import { OpenerCapture, useOpenerFocusReturn } from "@/components/ui/opener-focus"

function Sheet({
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Root>) {
  return <DialogPrimitive.Root data-slot="sheet" {...props} />
}

function SheetTrigger({
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Trigger>) {
  return <DialogPrimitive.Trigger data-slot="sheet-trigger" {...props} />
}

// The close button (right-2 top-2, a 40px box) reaches 24px into the p-6 box, over
// the title's first line; a title inside content that shows it keeps pr-8, so a
// long one wraps before the button instead of running under it.
const SheetCloseButtonContext = React.createContext(false)

function SheetPortal({
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Portal>) {
  return <DialogPrimitive.Portal data-slot="sheet-portal" {...props} />
}

function SheetClose({
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Close>) {
  return <DialogPrimitive.Close data-slot="sheet-close" {...props} />
}

function SheetOverlay({
  className,
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Overlay>) {
  return (
    <DialogPrimitive.Overlay
      data-slot="sheet-overlay"
      className={cn(
        "fixed inset-0 z-50 bg-black/20 dark:bg-black/50",
        "data-[state=open]:animate-in data-[state=closed]:animate-out",
        "data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0",
        className
      )}
      {...props}
    />
  )
}

const sheetContentVariants = cva(
  [
    "fixed z-50 gap-4 bg-card p-6 overflow-x-hidden shadow-pop",
    "data-[state=open]:animate-in data-[state=closed]:animate-out",
    "data-[state=closed]:duration-300 data-[state=open]:duration-300",
  ],
  {
    variants: {
      side: {
        right: [
          "inset-y-0 right-0 h-full w-3/4 sm:max-w-sm border-l border-border sm:rounded-l-3xl",
          "data-[state=closed]:slide-out-to-right data-[state=open]:slide-in-from-right rtl:data-[state=closed]:slide-out-to-left rtl:data-[state=open]:slide-in-from-left",
        ],
        left: [
          "inset-y-0 left-0 h-full w-3/4 sm:max-w-sm border-r border-border sm:rounded-r-3xl",
          "data-[state=closed]:slide-out-to-left data-[state=open]:slide-in-from-left rtl:data-[state=closed]:slide-out-to-right rtl:data-[state=open]:slide-in-from-right",
        ],
        top: [
          "inset-x-0 top-0 h-auto border-b border-border rounded-b-3xl",
          "data-[state=closed]:slide-out-to-top data-[state=open]:slide-in-from-top",
        ],
        bottom: [
          "inset-x-0 bottom-0 h-auto border-t border-border rounded-t-3xl",
          "data-[state=closed]:slide-out-to-bottom data-[state=open]:slide-in-from-bottom",
        ],
      },
    },
    defaultVariants: {
      side: "right",
    },
  }
)

interface SheetContentProps
  extends React.ComponentProps<typeof DialogPrimitive.Content>,
    VariantProps<typeof sheetContentVariants> {
  hideCloseButton?: boolean
}

function SheetContent({
  side = "right",
  className,
  children,
  hideCloseButton = false,
  onInteractOutside,
  onCloseAutoFocus,
  ...props
}: SheetContentProps) {
  const t = useUiMessage()
  const openerFocus = useOpenerFocusReturn(onCloseAutoFocus)
  return (
    <SheetPortal>
      <SheetOverlay />
      <DialogPrimitive.Content
        data-slot="sheet-content"
        className={cn(sheetContentVariants({ side }), className)}
        onInteractOutside={(event) => {
          if (shouldPreventOverlayDismiss(event)) event.preventDefault()
          onInteractOutside?.(event)
        }}
        onCloseAutoFocus={openerFocus.onCloseAutoFocus}
        {...props}
      >
        <OpenerCapture targetRef={openerFocus.openerRef} />
        {!hideCloseButton && (
          <DialogPrimitive.Close
            className={cn(
              "absolute right-2 top-2 p-2.5 cursor-pointer rounded-lg transition-colors",
              "text-dim hover:bg-muted hover:text-foreground",
              "ring-offset-background focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:outline-hidden",
              "disabled:pointer-events-none"
            )}
          >
            <XIcon className="size-5" />
            <span className="sr-only">{t({ id: "common.close", defaultMessage: "Close" })}</span>
          </DialogPrimitive.Close>
        )}
        <SheetCloseButtonContext.Provider value={!hideCloseButton}>
          {children}
        </SheetCloseButtonContext.Provider>
      </DialogPrimitive.Content>
    </SheetPortal>
  )
}

function SheetHeader({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="sheet-header"
      className={cn("flex flex-col space-y-2", className)}
      {...props}
    />
  )
}

function SheetFooter({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="sheet-footer"
      className={cn("flex flex-col-reverse sm:flex-row sm:justify-end sm:space-x-2", className)}
      {...props}
    />
  )
}

function SheetTitle({
  className,
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Title>) {
  const clearClose = React.useContext(SheetCloseButtonContext)
  return (
    <DialogPrimitive.Title
      data-slot="sheet-title"
      className={cn("text-xl leading-tight text-foreground font-display font-title tracking-[-0.015em]", clearClose && "pr-8", className)}
      {...props}
    />
  )
}

function SheetDescription({
  className,
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Description>) {
  return (
    <DialogPrimitive.Description
      data-slot="sheet-description"
      className={cn("text-sm text-muted-foreground", className)}
      {...props}
    />
  )
}

export {
  Sheet,
  SheetTrigger,
  SheetPortal,
  SheetClose,
  SheetOverlay,
  SheetContent,
  SheetHeader,
  SheetFooter,
  SheetTitle,
  SheetDescription,
}
