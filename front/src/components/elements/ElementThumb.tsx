import { Type } from "lucide-react"

import { cn } from "@/lib/utils"
import type { Element } from "@/types/elements"

import { ElementImage } from "./ElementImage"
import { hexColor } from "./elementText"

/** An item in a list row: its first picture still in Media, its color, else a text tile (a voice's sample: the shared audio face). Decorative: the row names it. */
export function ElementThumb({ item, className }: { item: Element; className?: string }) {
  const image = item.images.find((one) => one.available) ?? item.images[0]
  const color = hexColor(item.text)
  if (image) return <ElementImage image={image} fallbackAlt={item.name} className={cn("size-8 shrink-0 rounded-md [&>svg]:size-4", className)} />
  return (
    <span
      style={color ? { backgroundColor: color } : undefined}
      data-testid={color ? "element-swatch" : undefined}
      className={cn(
        "flex size-8 shrink-0 items-center justify-center rounded-md text-dim ring-1 ring-inset ring-line2",
        !color && "bg-glass-chip",
        className,
      )}
    >
      {!color && <Type className="size-4" aria-hidden />}
    </span>
  )
}
