"use client"

import { useIntl } from "react-intl"
import { Anchor } from "lucide-react"
import { Button } from "@/components/ui/button"

interface AddHookActionProps {
  onAddHook: () => void
  active?: boolean
  disabled?: boolean
}

export function AddHookAction({ onAddHook, active, disabled }: AddHookActionProps) {
  const intl = useIntl()
  const label = intl.formatMessage({ id: "chat.quick.hook", defaultMessage: "Hook" })
  return (
    <Button
      aria-label={label}
      variant={active ? "default" : "outline"}
      size="sm"
      className="gap-2"
      onClick={onAddHook}
      disabled={disabled}
    >
      <Anchor className="size-4" />
      <span>{label}</span>
    </Button>
  )
}
