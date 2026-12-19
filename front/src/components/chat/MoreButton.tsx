"use client"

import { MoreHorizontal } from "lucide-react"
import { Button } from "@/components/ui/button"

interface MoreButtonProps {
  onClick: () => void
  disabled?: boolean
  /** The icon-only button's accessible name: what the sheet it opens is called. */
  label: string
}

export function MoreButton({ onClick, disabled, label }: MoreButtonProps) {
  return (
    <Button variant="outline" size="sm" onClick={onClick} disabled={disabled} aria-label={label}>
      <MoreHorizontal className="size-4" />
    </Button>
  )
}
