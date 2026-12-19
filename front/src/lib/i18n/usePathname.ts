"use client";

import { usePathname as useNextPathname } from "next/navigation";

import { stripRenderLocale } from "./routes";

/**
 * The page's path without its language: `/calendar`, `/pricing`. Use this one, never
 * next/navigation's: every page is rendered under `/[lang]/…`, so on the server Next
 * says `/en/calendar` where the browser says `/calendar`, and what reads it directly
 * renders two different trees (a hydration error).
 */
export function usePathname(): string {
  const pathname = useNextPathname();
  // Null in an isolated test and outside the router.
  return pathname ? stripRenderLocale(pathname) : pathname;
}
