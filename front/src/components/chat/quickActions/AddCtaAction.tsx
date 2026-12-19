"use client"

import { useIntl } from "react-intl"
import { MousePointerClick } from "lucide-react"
import { Button } from "@/components/ui/button"

interface AddCtaActionProps {
  onAddCta: () => void
  active?: boolean
  disabled?: boolean
}

export function AddCtaAction({ onAddCta, active, disabled }: AddCtaActionProps) {
  const intl = useIntl()
  const label = intl.formatMessage({ id: "chat.quick.cta", defaultMessage: "CTA" })
  return (
    <Button
      aria-label={label}
      variant={active ? "default" : "outline"}
      size="sm"
      className="gap-2"
      onClick={onAddCta}
      disabled={disabled}
    >
      <MousePointerClick className="size-4" />
      <span>{label}</span>
    </Button>
  )
}
