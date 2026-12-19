import type { IntlShape } from "react-intl";
import { toast } from "sonner";
import { ApiError } from "@/services/api";

/**
 * A draft card can be stale: an AI app or another tab scheduled the post
 * meanwhile. A draft-only act (its date, Archive) sends `expectStatus:
 * "draft"`, and the server refuses it under the post's lock with this code
 * (`back/app/services/posts/guards.py`) rather than change a scheduled post.
 */
export function isNoLongerDraft(err: unknown): boolean {
  return err instanceof ApiError && err.code === "post_status_changed";
}

/** What the user is told then; the caller reads the calendar again. */
export function sayNoLongerDraft(intl: IntlShape) {
  toast(
    intl.formatMessage({
      id: "calendar.draft.changed",
      defaultMessage: "This post changed and is no longer a draft — the calendar is up to date now",
    }),
  );
}
