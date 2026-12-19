import type { MediaLibraryUsage } from "@/services/mediaLibrary"

import { LibraryUsageBar } from "./LibraryUsageBar"

/** What the library holds. Its room is the storage it runs on: there is none to buy. */
export function LibrarySpacePanel({ usage }: { usage: MediaLibraryUsage; inline: boolean; onChanged: () => void }) {
  return <LibraryUsageBar usage={usage} />
}
