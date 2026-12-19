// front/src/app/[lang]/(protected)/calendar/_lib/useCalendarKeyboard.ts
"use client";
import { useEffect } from "react";

import type { CalendarPageView } from "./types";

interface UseCalendarKeyboardArgs {
  setView: (v: CalendarPageView) => void;
  /** "t": the row's Today button — the open view's period holding today. */
  onToday: () => void;
}

// Keyboard shortcuts. Bail when:
//  - Active element is an input / textarea / select / contenteditable
//  - Any Radix dialog/alert-dialog/sheet is open (data-state="open")
//  - Active element lives inside a [role="dialog"]
export function useCalendarKeyboard({ setView, onToday }: UseCalendarKeyboardArgs) {
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable)
      ) {
        return;
      }
      // Any open Radix dialog / alert-dialog (sheets render with role="dialog"
      // too) blocks shortcuts.
      if (
        document.querySelector(
          '[data-state="open"][role="dialog"], [data-state="open"][role="alertdialog"]'
        )
      ) {
        return;
      }
      const active = document.activeElement;
      if (active && active !== document.body && active.closest('[role="dialog"]')) {
        return;
      }
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      switch (e.key) {
        // "t" is the Today button; number keys 1-3 mirror Day | Week | Month;
        // 4 is the list mode (the Calendar | List toggle).
        case "t":
          e.preventDefault();
          onToday();
          break;
        case "1":
          e.preventDefault();
          setView("day");
          break;
        case "2":
          e.preventDefault();
          setView("week");
          break;
        case "3":
          e.preventDefault();
          setView("month");
          break;
        case "4":
          e.preventDefault();
          setView("posts");
          break;
        default:
          break;
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [setView, onToday]);
}
