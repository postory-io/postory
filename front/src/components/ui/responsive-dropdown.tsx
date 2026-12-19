"use client"

import * as React from "react"
import { CheckIcon } from "lucide-react"
import { useIntl } from "react-intl"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuCheckboxItem,
  DropdownMenuTrigger,
  DropdownMenuSub,
  DropdownMenuSubTrigger,
  DropdownMenuSubContent,
} from "@/components/ui/dropdown-menu"
import {
  Drawer,
  DrawerContent,
  DrawerHeader,
  DrawerTitle,
} from "@/components/ui/drawer"
import { useUiMessage } from "@/components/ui/use-ui-message"
import { useIsMobile } from "@/hooks/useIsMobile"
import { cn } from "@/lib/utils"

interface ResponsiveDropdownContextValue {
  open: boolean
  setOpen: (open: boolean) => void
  isMobile: boolean | undefined
  multiSelect: boolean
  preventNextOpen: () => void
}

const ResponsiveDropdownContext = React.createContext<ResponsiveDropdownContextValue | null>(null)

function useResponsiveDropdown() {
  const context = React.useContext(ResponsiveDropdownContext)
  if (!context) {
    throw new Error("useResponsiveDropdown must be used within ResponsiveDropdown")
  }
  return context
}

// === Root Component ===
interface ResponsiveDropdownProps {
  children: React.ReactNode
  open?: boolean
  onOpenChange?: (open: boolean) => void
  multiSelect?: boolean
}

function ResponsiveDropdown({
  children,
  open: controlledOpen,
  onOpenChange,
  multiSelect = false,
}: ResponsiveDropdownProps) {
  const isMobile = useIsMobile()
  const [uncontrolledOpen, setUncontrolledOpen] = React.useState(false)
  const preventOpenRef = React.useRef(false)

  const isControlled = controlledOpen !== undefined
  const open = isControlled ? controlledOpen : uncontrolledOpen

  const preventNextOpen = React.useCallback(() => {
    preventOpenRef.current = true
    // Auto-reset after the current frame in case stopPropagation
    // prevented the event from reaching Radix (so setOpen is never called to consume the flag)
    requestAnimationFrame(() => {
      preventOpenRef.current = false
    })
  }, [])

  const setOpen = React.useCallback(
    (value: boolean) => {
      if (value && preventOpenRef.current) {
        preventOpenRef.current = false
        return
      }
      preventOpenRef.current = false
      if (!isControlled) {
        setUncontrolledOpen(value)
      }
      onOpenChange?.(value)
    },
    [isControlled, onOpenChange]
  )

  // During SSR/hydration, isMobile is undefined - render dropdown as default
  if (isMobile === undefined) {
    return (
      <DropdownMenu open={open} onOpenChange={setOpen}>
        <ResponsiveDropdownContext.Provider value={{ open, setOpen, isMobile, multiSelect, preventNextOpen }}>
          {children}
        </ResponsiveDropdownContext.Provider>
      </DropdownMenu>
    )
  }

  if (isMobile) {
    return (
      <Drawer open={open} onOpenChange={setOpen}>
        <ResponsiveDropdownContext.Provider value={{ open, setOpen, isMobile, multiSelect, preventNextOpen }}>
          {children}
        </ResponsiveDropdownContext.Provider>
      </Drawer>
    )
  }

  return (
    <DropdownMenu open={open} onOpenChange={setOpen}>
      <ResponsiveDropdownContext.Provider value={{ open, setOpen, isMobile, multiSelect, preventNextOpen }}>
        {children}
      </ResponsiveDropdownContext.Provider>
    </DropdownMenu>
  )
}

// === Trigger Component ===
interface ResponsiveDropdownTriggerProps {
  children: React.ReactNode
  asChild?: boolean
}

function ResponsiveDropdownTrigger({ children, asChild }: ResponsiveDropdownTriggerProps) {
  const { isMobile, setOpen, open } = useResponsiveDropdown()
  const triggerFocusClassName = "focus-visible:ring-0 focus-visible:shadow-none"

  if (isMobile) {
    // For Drawer, we need a button that toggles the drawer
    if (asChild && React.isValidElement(children)) {
      const child = children as React.ReactElement<Record<string, unknown>>
      const childProps = child.props
      const childClassName = typeof childProps.className === "string" ? childProps.className : undefined

      return React.cloneElement(child, {
        className: cn(childClassName, triggerFocusClassName),
        onClick: (e: React.MouseEvent) => {
          if (typeof childProps.onClick === "function") {
            childProps.onClick(e)
          }
          if (!e.defaultPrevented) {
            setOpen(!open)
          }
        },
      })
    }
    return (
      <button className={triggerFocusClassName} onClick={() => setOpen(!open)}>
        {children}
      </button>
    )
  }

  if (asChild && React.isValidElement(children)) {
    const child = children as React.ReactElement<Record<string, unknown>>
    const childProps = child.props
    const childClassName = typeof childProps.className === "string" ? childProps.className : undefined
    const styledChild = React.cloneElement(child, {
      className: cn(childClassName, triggerFocusClassName),
    })
    return <DropdownMenuTrigger asChild>{styledChild}</DropdownMenuTrigger>
  }

  return (
    <DropdownMenuTrigger asChild={asChild} className={triggerFocusClassName}>
      {children}
    </DropdownMenuTrigger>
  )
}

// === Content Component ===
interface ResponsiveDropdownContentProps {
  children: React.ReactNode
  title?: string
  align?: "start" | "center" | "end"
  side?: "top" | "bottom" | "left" | "right"
  className?: string
  /** When provided, shows a "Clear" button in the mobile drawer header */
  onClear?: () => void
  /** False: on close the focus stays where an item's action put it (the composer), not back on the trigger. */
  returnFocus?: boolean
}

function ResponsiveDropdownContent({
  children,
  title,
  align = "start",
  side,
  className,
  onClear,
  returnFocus = true,
}: ResponsiveDropdownContentProps) {
  const { isMobile, setOpen } = useResponsiveDropdown()
  const t = useUiMessage()
  const onCloseAutoFocus = returnFocus ? undefined : (e: Event) => e.preventDefault()

  if (isMobile) {
    return (
      <DrawerContent
        onCloseAutoFocus={onCloseAutoFocus}
        className="max-h-[70vh] pb-8"
        data-testid="responsive-menu"
        data-variant="drawer"
      >
        {title ? (
          <DrawerHeader className="mb-4">
            <div className="flex items-center justify-between">
              <DrawerTitle>{title}</DrawerTitle>
              {onClear && (
                <button
                  type="button"
                  onClick={() => {
                    onClear()
                    setOpen(false)
                  }}
                  className="text-sm text-muted-foreground hover:text-foreground transition-colors"
                >
                  {t({ id: "common.clear", defaultMessage: "Clear" })}
                </button>
              )}
            </div>
          </DrawerHeader>
        ) : (
          <DrawerTitle className="sr-only">{t({ id: "common.menu", defaultMessage: "Menu" })}</DrawerTitle>
        )}
        <div className="overflow-y-auto px-6">{children}</div>
      </DrawerContent>
    )
  }

  return (
    <DropdownMenuContent
      align={align}
      side={side}
      className={className}
      onCloseAutoFocus={onCloseAutoFocus}
      data-testid="responsive-menu"
      data-variant="dropdown"
    >
      {children}
    </DropdownMenuContent>
  )
}

// === Item Component (Single Select) ===
interface ResponsiveDropdownItemProps {
  children: React.ReactNode
  onClick?: () => void
  selected?: boolean
  className?: string
  disabled?: boolean
}

function ResponsiveDropdownItem({
  children,
  onClick,
  selected,
  className,
  disabled,
}: ResponsiveDropdownItemProps) {
  const { isMobile, setOpen, multiSelect } = useResponsiveDropdown()

  const handleClick = () => {
    onClick?.()
    // Close after selection for single-select
    if (!multiSelect) {
      setOpen(false)
    }
  }

  if (isMobile) {
    return (
      <button
        onClick={handleClick}
        disabled={disabled}
        className={cn(
          "flex w-full cursor-pointer items-center gap-2 rounded-lg px-3 py-3 text-left text-sm transition-colors",
          "hover:bg-spot-text/[0.07] focus:bg-spot-text/[0.07] focus:outline-none",
          selected && "bg-spot/[0.07]",
          disabled && "pointer-events-none opacity-50",
          className
        )}
      >
        {children}
      </button>
    )
  }

  return (
    <DropdownMenuItem
      onClick={handleClick}
      disabled={disabled}
      className={cn(selected && "bg-spot/[0.07]", className)}
    >
      {children}
    </DropdownMenuItem>
  )
}

// === Checkbox Item Component (Multi Select) ===
interface ResponsiveDropdownCheckboxItemProps {
  children: React.ReactNode
  checked: boolean
  onCheckedChange: (checked: boolean) => void
  className?: string
  disabled?: boolean
}

function ResponsiveDropdownCheckboxItem({
  children,
  checked,
  onCheckedChange,
  className,
  disabled,
}: ResponsiveDropdownCheckboxItemProps) {
  const { isMobile } = useResponsiveDropdown()
  const labelId = React.useId()

  if (isMobile) {
    // A checkbox named by its label span: the check mark beside the label
    // must not take the item's name away once it is ticked.
    return (
      <button
        type="button"
        role="checkbox"
        aria-checked={checked}
        aria-labelledby={labelId}
        onClick={() => onCheckedChange(!checked)}
        disabled={disabled}
        className={cn(
          "flex w-full cursor-pointer items-center gap-3 rounded-lg px-3 py-3 text-left text-sm transition-colors",
          "hover:bg-spot-text/[0.07] focus:bg-spot-text/[0.07] focus:outline-none",
          disabled && "pointer-events-none opacity-50",
          className
        )}
      >
        <div
          className={cn(
            "flex size-5 items-center justify-center rounded-[2px] border transition-colors shrink-0",
            checked
              ? "border-accent bg-accent text-accent-foreground"
              : "border-input bg-card"
          )}
        >
          {checked && <CheckIcon className="size-3" aria-hidden="true" />}
        </div>
        <span id={labelId}>{children}</span>
      </button>
    )
  }

  return (
    <DropdownMenuCheckboxItem
      checked={checked}
      onCheckedChange={onCheckedChange}
      onSelect={(e) => e.preventDefault()}
      disabled={disabled}
      className={className}
    >
      {children}
    </DropdownMenuCheckboxItem>
  )
}

// === Clear Button Component ===
// Renders children and prevents the dropdown from opening when clicked
interface ResponsiveDropdownClearButtonProps {
  onClear: () => void
  children: React.ReactNode
  className?: string
}

function ResponsiveDropdownClearButton({ onClear, children, className }: ResponsiveDropdownClearButtonProps) {
  const { preventNextOpen } = useResponsiveDropdown()
  const intl = useIntl()

  return (
    <span
      role="button"
      tabIndex={0}
      aria-label={intl.formatMessage({ id: "common.clear", defaultMessage: "Clear" })}
      className={cn("p-0.5", className)}
      onKeyDown={(e) => {
        if (e.key !== "Enter" && e.key !== " ") return
        e.stopPropagation()
        e.preventDefault()
        preventNextOpen()
        onClear()
      }}
      onPointerDown={(e) => {
        e.stopPropagation()
        preventNextOpen()
      }}
      onClick={(e) => {
        e.stopPropagation()
        e.preventDefault()
        onClear()
      }}
    >
      {children}
    </span>
  )
}

// === Sub Menu Components ===
// Desktop: Radix submenu (hover to open, with chevron)
// Mobile: Renders as a label + inline items (no nesting in drawer)

interface ResponsiveDropdownSubProps {
  children: React.ReactNode
}

function ResponsiveDropdownSub({ children }: ResponsiveDropdownSubProps) {
  const { isMobile } = useResponsiveDropdown()

  if (isMobile) {
    // On mobile, flatten submenu into the drawer
    return <div className="flex flex-col">{children}</div>
  }

  return <DropdownMenuSub>{children}</DropdownMenuSub>
}

interface ResponsiveDropdownSubTriggerProps {
  children: React.ReactNode
  className?: string
}

function ResponsiveDropdownSubTrigger({ children, className }: ResponsiveDropdownSubTriggerProps) {
  const { isMobile } = useResponsiveDropdown()

  if (isMobile) {
    // On mobile, render as a section label/subtitle
    return (
      <div
        className={cn(
          "flex items-center gap-2 px-3 pt-3 pb-1 text-xs font-medium text-faint",
          className
        )}
      >
        {children}
      </div>
    )
  }

  return (
    <DropdownMenuSubTrigger className={className}>
      {children}
    </DropdownMenuSubTrigger>
  )
}

interface ResponsiveDropdownSubContentProps {
  children: React.ReactNode
  className?: string
}

function ResponsiveDropdownSubContent({ children, className }: ResponsiveDropdownSubContentProps) {
  const { isMobile } = useResponsiveDropdown()

  if (isMobile) {
    // On mobile, render children inline (no nesting)
    return <div className={className}>{children}</div>
  }

  return (
    <DropdownMenuSubContent className={className}>
      {children}
    </DropdownMenuSubContent>
  )
}

export {
  ResponsiveDropdown,
  ResponsiveDropdownTrigger,
  ResponsiveDropdownContent,
  ResponsiveDropdownItem,
  ResponsiveDropdownCheckboxItem,
  ResponsiveDropdownClearButton,
  ResponsiveDropdownSub,
  ResponsiveDropdownSubTrigger,
  ResponsiveDropdownSubContent,
  useResponsiveDropdown,
}
