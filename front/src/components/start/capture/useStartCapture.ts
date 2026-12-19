"use client";

import { useCallback, useEffect, useState } from "react";
import { useIntl } from "react-intl";

import { captureWhenReady } from "@/lib/analyticsReady";

import { CAPTURE_LIMITS, decodeCapture, type StartCapture } from "./captureFragment";
import { onCaptureStashed, takeCapture } from "./captureStash";

export interface StartCaptureState {
  /** The source waiting above the composer until Send, or null. */
  capture: StartCapture | null;
  /** Why an arrived capture was not seeded, or null. */
  notice: string | null;
  /** "Remove source", or a send that carried it: the source goes, the composer keeps its text. */
  clear: () => void;
  dismissNotice: () => void;
}

/**
 * The start page's "Share to Postory" capture: taken from this
 * tab's stash (useCaptureIntake put it there) once the user is known, decoded,
 * and handed to `onCapture` with the instruction it seeds — never sent. A
 * capture that does not read, or is over the text limit, seeds nothing and says
 * so. Analytics get its kind and outcome, never its content.
 */
export function useStartCapture({
  hasUser,
  onCapture,
}: {
  hasUser: boolean;
  onCapture: (instruction: string) => void;
}): StartCaptureState {
  const intl = useIntl();
  const [capture, setCapture] = useState<StartCapture | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const take = useCallback(() => {
    const raw = takeCapture();
    if (raw === null) return;
    const read = decodeCapture(raw);
    captureWhenReady("start_capture_received", read.ok ? { kind: read.capture.kind, ok: true } : { ok: false, reason: read.reason });
    if (!read.ok) {
      setCapture(null);
      setNotice(
        read.reason === "text_too_long"
          ? intl.formatMessage(
              {
                id: "start.capture.too_long",
                defaultMessage: "This selection is over {max, number} characters. Select a shorter passage and share it again.",
              },
              { max: CAPTURE_LIMITS.text },
            )
          : intl.formatMessage({ id: "start.capture.unreadable", defaultMessage: "This capture could not be read" }),
      );
      return;
    }
    setNotice(null);
    setCapture(read.capture);
    onCapture(
      read.capture.kind === "page"
        ? intl.formatMessage({ id: "start.capture.instruction_page", defaultMessage: "Write a post about this page" })
        : intl.formatMessage({
            id: "start.capture.instruction_selection",
            defaultMessage: "Write a post based on this quote",
          }),
    );
    // onCapture only writes state through stable setters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [intl]);

  useEffect(() => {
    if (!hasUser) return;
    // Read from the tab's storage, outside React: taken after this commit.
    let live = true;
    queueMicrotask(() => live && take());
    const stop = onCaptureStashed(take);
    return () => {
      live = false;
      stop();
    };
  }, [hasUser, take]);

  return {
    capture,
    notice,
    clear: useCallback(() => setCapture(null), []),
    dismissNotice: useCallback(() => setNotice(null), []),
  };
}
