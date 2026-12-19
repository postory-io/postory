/**
 * The site's public examples (`GET /api/public/showcase`): none by default — the app's gallery
 * then shows no Videos tab. A test that wants examples passes its own with `showcaseHandler`.
 */
import { http, HttpResponse } from "msw";

import type { ShowcaseItem } from "@/services/showcase";

import { api } from "../base";

export function showcaseHandler(items: ShowcaseItem[] = []) {
  return http.get(api("/api/public/showcase"), () => HttpResponse.json({ items }));
}

export const defaultShowcaseHandlers = [showcaseHandler()];
