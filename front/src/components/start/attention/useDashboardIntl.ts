"use client";

import { useCallback } from "react";
import { useIntl } from "react-intl";

export type DashboardMessageValues = Record<string, string | number>;
export type DashboardTranslate = (
  id: string,
  defaultMessage: string,
  values?: DashboardMessageValues,
) => string;

/**
 * The `dashboard.` messages the start page's attention rows, the card pill and
 * the post composer hook still read, under their old ids (the catalogue keeps
 * them; `locales/callSites.test.ts` binds the prefix through
 * `PREFIXED_TRANSLATORS`). A pure module takes a `DashboardTranslate` parameter.
 */
export function useDashboardIntl(): DashboardTranslate {
  const intl = useIntl();
  return useCallback(
    (id, defaultMessage, values) =>
      intl.formatMessage({ id: `dashboard.${id}`, defaultMessage }, values),
    [intl],
  );
}
