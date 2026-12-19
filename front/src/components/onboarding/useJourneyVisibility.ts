"use client";

import { useCallback, useState } from "react";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import { useAuth } from "@/hooks/useAuth";
import { showOnboarding, skipAllOnboarding } from "@/services/onboarding";

/**
 * Hide and Show for the journey, from the header's "Setup" popover. Hiding is
 * reversible, so it asks nothing: it hides at once and the toast carries an
 * Undo; afterwards the popover has "Show setup". Both refresh the user, whose
 * `skipped_all` the launcher reads.
 */
export function useJourneyVisibility() {
  const intl = useIntl();
  const { refreshUser } = useAuth();
  const [busy, setBusy] = useState(false);

  const failed = useCallback(
    (error: unknown) => {
      console.error("Failed to change the journey's visibility:", error);
      toast.error(
        intl.formatMessage({
          id: "onboarding.journey.visibility_failed",
          defaultMessage: "Couldn’t update your setup steps. Please try again.",
        }),
      );
    },
    [intl],
  );

  const settle = useCallback(async () => {
    await refreshUser();
  }, [refreshUser]);

  /** Resolves true once the journey shows again. */
  const show = useCallback(async (): Promise<boolean> => {
    setBusy(true);
    try {
      await showOnboarding();
      await settle();
      return true;
    } catch (error) {
      failed(error);
      return false;
    } finally {
      setBusy(false);
    }
  }, [failed, settle]);

  const hide = useCallback(async (): Promise<boolean> => {
    setBusy(true);
    try {
      await skipAllOnboarding();
      await settle();
    } catch (error) {
      failed(error);
      return false;
    } finally {
      setBusy(false);
    }
    // The toast names the header pill by the pill's own message, so the two
    // always match.
    toast(
      intl.formatMessage(
        {
          id: "onboarding.journey.hidden",
          defaultMessage: "Setup steps hidden. Find them under “{setup}” in the header.",
        },
        { setup: intl.formatMessage({ id: "onboarding.popover.setup", defaultMessage: "Setup" }) },
      ),
      {
        action: {
          label: intl.formatMessage({ id: "onboarding.journey.undo", defaultMessage: "Undo" }),
          onClick: () => void show(),
        },
      },
    );
    return true;
  }, [failed, intl, settle, show]);

  return { hide, show, busy };
}
