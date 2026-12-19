import type { ScheduledPostMode } from "@/types/scheduled-post"

/** A delivery time as the composer's date and time fields hold it (local `yyyy-MM-dd`, `HH:mm`). */
export interface AccountSchedule {
  date: string
  time: string
}

/** The plan's delivery mode; `mixed` while an opened plan keeps rows of both modes. */
export type ScheduleComposerMode = ScheduledPostMode | "mixed"
