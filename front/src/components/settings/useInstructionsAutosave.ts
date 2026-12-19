"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError } from "@/services/api";

/**
 * The cap on every instruction a user writes for the Postory Agent — the
 * server's `MAX_INSTRUCTIONS_CHARS` (back/app/schemas/creator_settings.py),
 * which refuses a longer one with a 422.
 */
export const MAX_INSTRUCTIONS_CHARS = 2000;

export type InstructionsSaveResult = "saved" | "too_long" | "failed";
export type InstructionsSaveState = "idle" | "saving" | InstructionsSaveResult;

/** The server's refusal of a text over the cap, read from its validation `type`, never its words. */
export function isTooLongRefusal(err: unknown): boolean {
  if (!(err instanceof ApiError) || err.status !== 422) return false;
  const detail = err.body?.detail;
  return (
    Array.isArray(detail) &&
    detail.some(
      (item) => typeof item === "object" && item !== null && (item as { type?: unknown }).type === "string_too_long",
    )
  );
}

interface AutosaveOptions<T> {
  /** The field's current value, as the form holds it. */
  value: T;
  /** Sends one value; `auto` is true for a save the user did not press Save for. */
  save: (value: T, auto: boolean) => Promise<InstructionsSaveResult>;
  /** True when the value cannot be saved as it is (a text over the cap). */
  tooLong: (value: T) => boolean;
  /** Read-only, or not loaded yet: nothing is saved. */
  disabled?: boolean;
}

/**
 * One instructions field saved without its Save button: on the
 * textarea's blur, on a switch's change, and when the form unmounts with an
 * unsaved edit. A blur comes before the click that left the section, and the
 * request outlives the unmounted form, so the text a user typed is kept when
 * they move to another Settings section. An unchanged value sends nothing, nor
 * does one already sent: a refused one waits for the user's Save. Save itself
 * sends nothing for a value the server holds or one on its way (Save clicked
 * from the focused textarea: its blur has just sent it), only a changed or a
 * refused one.
 */
export function useInstructionsAutosave<T>({ value, save, tooLong, disabled = false }: AutosaveOptions<T>) {
  const [state, setState] = useState<InstructionsSaveState>("idle");
  // What the server holds, and the last value sent — on its way, or refused —
  // as JSON keys. An automatic save of either would only repeat itself.
  const savedKey = useRef<string>(JSON.stringify(value));
  const sentKey = useRef<string | null>(null);
  // The request on its way, if any: a Save of the same value waits for it.
  const inFlight = useRef<{ key: string; done: Promise<InstructionsSaveResult> } | null>(null);
  const latest = useRef({ value, save, tooLong, disabled });
  useEffect(() => {
    latest.current = { value, save, tooLong, disabled };
  });

  /** The value now on the server (after a load). */
  const markSaved = useCallback((saved: T) => {
    savedKey.current = JSON.stringify(saved);
  }, []);

  const flush = useCallback(async (auto: boolean, next?: T) => {
    const { value: current, save: send, tooLong: over, disabled: off } = latest.current;
    if (off) return;
    const target = next === undefined ? current : next;
    const key = JSON.stringify(target);
    if (auto && (key === savedKey.current || key === sentKey.current)) return;
    if (!auto && inFlight.current?.key === key) {
      await inFlight.current.done;
      return;
    }
    if (over(target)) {
      setState("too_long");
      return;
    }
    if (!auto && key === savedKey.current) {
      setState("saved");
      return;
    }
    sentKey.current = key;
    setState("saving");
    const done = send(target, auto);
    inFlight.current = { key, done };
    let result: InstructionsSaveResult;
    try {
      result = await done;
    } finally {
      if (inFlight.current?.done === done) inFlight.current = null;
    }
    if (result === "saved") savedKey.current = key;
    setState(result);
  }, []);

  // A route change that unmounts the form with no blur first (the browser's
  // Back) still saves. The refs are read at unmount on purpose: the latest
  // value, not the one of the first render.
  useEffect(
    () => () => {
      const { value: current, save: send, tooLong: over, disabled: off } = latest.current;
      const key = JSON.stringify(current);
      if (off || over(current) || key === savedKey.current || key === sentKey.current) return;
      void send(current, true);
    },
    [],
  );

  return { state, flush, markSaved };
}
