/**
 * A Studio chat's Plan tab (GET /api/sessions/{id}/plan), and the calendar
 * grid's read of a window's "Publish now" deliveries (none by default).
 */
import { http, HttpResponse } from "msw";

import { api } from "../base";

export function calendarHandlers() {
  return [
    http.get(api("/api/sessions/:sessionId/plan"), ({ request }) => {
      const start = new URL(request.url).searchParams.get("start") ?? new Date().toISOString();
      return HttpResponse.json({ start, end: start, accounts: [], items: [] });
    }),
    http.get(api("/api/v1/calendar/history/publications"), () =>
      HttpResponse.json({ publications: [], next_cursor: null }),
    ),
  ];
}

export const defaultCalendarHandlers = [...calendarHandlers()];
