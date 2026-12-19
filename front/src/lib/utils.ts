import { clsx, type ClassValue } from "clsx"
import { extendTailwindMerge } from "tailwind-merge"

// `font-title` is a font WEIGHT (globals.css `--font-weight-title`); unknown to
// tailwind-merge it would read as a font family and drop `font-display`.
// The theme's shadows (`--shadow-*`) are box shadows, not shadow colours, so a
// later one replaces an earlier (the glass popover's over PopoverContent's).
const twMerge = extendTailwindMerge({
  extend: { theme: { "font-weight": ["title"], shadow: ["card", "float", "pop", "glass", "seg-on"] } },
})

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}
