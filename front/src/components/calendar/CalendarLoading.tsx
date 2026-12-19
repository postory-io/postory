import { Loader2 } from "lucide-react";

/** The same section loader for every calendar view and posts-list tab. */
export function CalendarLoading() {
  return (
    <div data-calendar-loading className="flex min-h-0 flex-1 items-center justify-center">
      <Loader2 className="size-6 animate-spin text-muted-foreground" />
    </div>
  );
}
