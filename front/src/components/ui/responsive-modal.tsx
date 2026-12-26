"use client";

import * as React from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import {
  Drawer,
  DrawerContent,
  DrawerDescription,
  DrawerHeader,
  DrawerTitle,
} from "@/components/ui/drawer";
import { useIsMobile } from "@/hooks/useIsMobile";
import { cn } from "@/lib/utils";

/**
 * Which surface this modal wears on **desktop**. Mobile is a drawer either way.
 *
 * - `"sheet"` (the default, and what every caller written before 2026-09-20
 *   gets) — the 400px right-hand panel.
 * - `"dialog"` — a centered modal. For a short form that is a decision in
 *   itself: a side panel reads as "more settings", and a spend the user is
 *   about to confirm is not a setting.
 *
 * It is opt-in precisely so no existing caller moves.
 */
type ResponsiveModalVariant = "sheet" | "dialog";

type Surface = ResponsiveModalVariant | "drawer";

/**
 * Root → Content/Header/Title/Description must agree on the primitive: a
 * `DialogTitle` inside a `Sheet` is an unparented Radix title and throws. The
 * surface therefore travels by context rather than by every part working it out.
 */
const SurfaceContext = React.createContext<Surface>("sheet");

/**
 * An open modal keeps the surface it opened on. A phone turned on its side
 * crosses the breakpoint, and another surface is another tree: the form in it
 * would start again, empty. What is kept is the first width known (`useIsMobile`
 * answers `undefined` before it), until the next opening.
 */
function useIsMobileAtOpening(open: boolean | undefined) {
  const isMobile = useIsMobile();
  const [kept, setKept] = React.useState<{ open?: boolean; isMobile?: boolean }>({});
  let current = kept;
  if (kept.open !== open || (open && kept.isMobile === undefined && isMobile !== undefined)) {
    current = { open, isMobile: open ? isMobile : kept.isMobile };
    setKept(current);
  }
  return current.isMobile ?? isMobile;
}

// === Root Component ===
interface ResponsiveModalProps {
  children: React.ReactNode;
  /** Opt in to moving focus into mobile drawers on open. */
  autoFocus?: boolean;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  /** Desktop presentation. Defaults to the side sheet. */
  variant?: ResponsiveModalVariant;
}

function ResponsiveModal({
  children,
  open,
  onOpenChange,
  autoFocus,
  variant = "sheet",
}: ResponsiveModalProps) {
  const surface: Surface = useIsMobileAtOpening(open) ? "drawer" : variant;

  const inner = surface === "drawer" ? (
    <Drawer open={open} onOpenChange={onOpenChange} autoFocus={autoFocus}>
      {children}
    </Drawer>
  ) : surface === "dialog" ? (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {children}
    </Dialog>
  ) : (
    <Sheet open={open} onOpenChange={onOpenChange}>
      {children}
    </Sheet>
  );

  return <SurfaceContext.Provider value={surface}>{inner}</SurfaceContext.Provider>;
}

// === Content Component ===
interface ResponsiveModalContentProps {
  children: React.ReactNode;
  className?: string;
  classNameWrapper?: string;
  classNameWrapperMobile?: string;
  /** Forwarded verbatim to whichever surface renders, so callers can label it. */
  "data-testid"?: string;
  "data-platform"?: string;
  /** Forwarded to every surface (all three are Radix dialog content): a caller
   *  with a popover of its own calls `preventDefault` so one Esc closes only it. */
  onEscapeKeyDown?: (event: KeyboardEvent) => void;
  /** Forwarded the same way: `preventDefault` keeps Radix from focusing the
   *  first control on open, for a form whose first control reads as a choice. */
  onOpenAutoFocus?: (event: Event) => void;
  /** Forwarded the same way: `preventDefault` keeps Radix from returning focus
   *  to the trigger on close, for a caller that sends focus somewhere else. */
  onCloseAutoFocus?: (event: Event) => void;
}

function ResponsiveModalContent({
  children,
  className,
  classNameWrapper,
  classNameWrapperMobile,
  onEscapeKeyDown,
  onOpenAutoFocus,
  onCloseAutoFocus,
  ...identity
}: ResponsiveModalContentProps) {
  const surface = React.useContext(SurfaceContext);

  if (surface === "dialog") {
    return (
      <DialogContent
        data-variant="dialog"
        // `p-0` + a flex column so the caller can scroll the body and pin a
        // footer to the bottom edge; the dialog's own `grid gap-4` cannot.
        className={cn("flex max-h-[85vh] flex-col gap-0 p-0 sm:max-w-lg", className)}
        onEscapeKeyDown={onEscapeKeyDown}
        onOpenAutoFocus={onOpenAutoFocus}
        onCloseAutoFocus={onCloseAutoFocus}
        {...identity}
      >
        <div className={cn("flex min-h-0 flex-1 flex-col", classNameWrapper)}>{children}</div>
      </DialogContent>
    );
  }

  if (surface === "drawer") {
    return (
      <DrawerContent
        data-variant="drawer"
        // Centred when the caller caps its width (or the phone was turned with it open).
        className={cn("mx-auto max-h-[80vh]", className)}
        onEscapeKeyDown={onEscapeKeyDown}
        onOpenAutoFocus={onOpenAutoFocus}
        onCloseAutoFocus={onCloseAutoFocus}
        {...identity}
      >
        <div
          className={cn("overflow-y-auto px-6 pb-6", classNameWrapperMobile)}
        >
          {children}
        </div>
      </DrawerContent>
    );
  }

  return (
    <SheetContent
      side="right"
      data-variant="sheet"
      className={cn("w-[400px] max-w-full sm:max-w-[400px] overflow-y-auto", className)}
      onEscapeKeyDown={onEscapeKeyDown}
      onOpenAutoFocus={onOpenAutoFocus}
      onCloseAutoFocus={onCloseAutoFocus}
      {...identity}
    >
      <div className={classNameWrapper}>{children}</div>
    </SheetContent>
  );
}

// === Header Component ===
function ResponsiveModalHeader({
  className,
  ...props
}: React.ComponentProps<"div">) {
  const surface = React.useContext(SurfaceContext);

  if (surface === "drawer") {
    return <DrawerHeader className={className} {...props} />;
  }

  if (surface === "dialog") {
    return <DialogHeader className={className} {...props} />;
  }

  return <SheetHeader className={className} {...props} />;
}

// === Title Component ===
function ResponsiveModalTitle({
  className,
  ...props
}: React.ComponentProps<"div">) {
  const surface = React.useContext(SurfaceContext);

  if (surface === "drawer") {
    return (
      <DrawerTitle
        className={className}
        {...(props as React.ComponentProps<typeof DrawerTitle>)}
      />
    );
  }

  if (surface === "dialog") {
    return (
      <DialogTitle
        className={className}
        {...(props as React.ComponentProps<typeof DialogTitle>)}
      />
    );
  }

  return <SheetTitle className={className} {...props} />;
}

// === Description Component ===
function ResponsiveModalDescription({
  className,
  ...props
}: React.ComponentProps<"p">) {
  const surface = React.useContext(SurfaceContext);

  if (surface === "drawer") {
    return (
      <DrawerDescription
        className={className}
        {...(props as React.ComponentProps<typeof DrawerDescription>)}
      />
    );
  }

  if (surface === "dialog") {
    return (
      <DialogDescription
        className={className}
        {...(props as React.ComponentProps<typeof DialogDescription>)}
      />
    );
  }

  return <SheetDescription className={className} {...props} />;
}

export {
  ResponsiveModal,
  ResponsiveModalContent,
  ResponsiveModalHeader,
  ResponsiveModalTitle,
  ResponsiveModalDescription,
};
