import { IoMdAddCircleOutline } from "@/components/ui/reactIconsSubset"
import { cn } from "@/lib/utils"

/**
 * "Add to thread" glyph: a ringed plus that inherits the button's current text
 * color, matching the other footer action icons. Used for the make-a-thread /
 * add-a-part action button.
 */
export function ThreadPlusIcon({ className }: { className?: string }) {
  return <IoMdAddCircleOutline className={cn("size-[1.15rem]", className)} />
}
