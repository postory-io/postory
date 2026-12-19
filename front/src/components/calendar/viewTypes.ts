// Calendar-owned calendar view type. Relocated from the retired Scheduler
// calendar components so the calendar has no dependency on the deleted code.
// The page's list mode (Drafts · Scheduled · Published) is not a calendar
// view: it is `posts` in _lib/types.ts (URL ?view=list).
// Day | Week | Month: the "Up next today"
// agenda view was retired — Today is a button that jumps to the current period.
export type CalendarView = "month" | "week" | "day"
