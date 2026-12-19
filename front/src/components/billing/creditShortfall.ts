import type { IntlShape } from "react-intl";

import type { LimitErrorDetail } from "@/services/api";

export interface CreditShortfall {
  balance: number;
  cost: number;
  needed: number;
}

/** Nothing costs credits here, so nothing is ever short of them. */
export function creditShortfall(_detail: LimitErrorDetail): CreditShortfall | null {
  return null;
}

export function buyCreditsLink(_href: string | undefined): { neededCredits?: number } | null {
  return null;
}

export function chatShortfallMessage(_intl: IntlShape, _detail: LimitErrorDetail): string | null {
  return null;
}

export function shortfallText(_intl: IntlShape, _shortfall: CreditShortfall): string {
  return "";
}

export function creditShortHint(
  _intl: IntlShape,
  _cost: number | null | undefined,
  _balance: number | "unlimited" | null | undefined,
): string | null {
  return null;
}
