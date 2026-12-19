import type { IntlShape } from "react-intl";

/**
 * The one rule every surface prints a credit balance by — the sidebar and the
 * Profile Audit order card: the figure the API sends, rounded to two decimals and
 * written in the app's language ("5 108,77", "400", "1.5"). Never floored —
 * /followers floored and read 5 518 beside the sidebar's 5 518,77 — and never
 * `toLocaleString`, which follows the browser's locale, not the app's.
 */
export function formatCreditBalance(intl: IntlShape, balance: number): string {
  return intl.formatNumber(Math.round(balance * 100) / 100, { maximumFractionDigits: 2 });
}
